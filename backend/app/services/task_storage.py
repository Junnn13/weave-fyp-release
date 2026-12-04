"""SQLite history for one controlled local backend process; no provider payloads."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import statistics
import time
from contextlib import contextmanager

STATUSES = ("pending", "running", "completed", "failed", "needs_review")
RETENTION = 30 * 86400
COOKIE = "weave_task_scope"
SCOPE = re.compile(r"^[a-f0-9]{64}$")
IDENTIFIER = re.compile(r"^[a-f0-9]{32}$")


def owner(scope):
    return hashlib.sha256(scope.encode()).hexdigest() if SCOPE.fullmatch(scope) else ""


_SAFE_OUTPUT_METADATA_KEYS = frozenset({
    "prompt_version", "prompt_sha256", "planner_model", "reasoning_model",
    "planner_attempts", "reasoning_attempts", "planner_prompt_tokens",
    "planner_completion_tokens", "planner_total_tokens",
    "reasoning_prompt_tokens", "reasoning_completion_tokens",
    "reasoning_total_tokens", "reasoning_output_budget",
    "reasoning_retry_output_budget", "truncation_retry_used",
    "response_repair", "reasoning_attempts_detail", "queries_executed",
    "pages_selected", "pages_fetched", "reasoning_context_characters",
    "reasoning_context_truncated", "document_context_supplied",
    "provided_inputs_supplied", "context_truncated", "model", "attempts",
    "context_characters",
})

_SAFE_AGENT_METADATA_KEYS = {
    "reason", "attempts", "validation_category", "diagnostic_id", "output_schema",
    "prompt_version", "prompt_sha256", "human_review_required",
    "external_action_taken", "documents_processed", "extraction_error_count",
    "reasoning_cached", "missing_agents", "blocked_by", "finish_reason",
    "planner_prompt_tokens", "planner_completion_tokens", "planner_total_tokens",
    "reasoning_prompt_tokens", "reasoning_completion_tokens",
    "reasoning_total_tokens", "reasoning_output_budget",
    "reasoning_retry_output_budget", "truncation_retry_used",
    "response_repair", "provider_category", "source_diagnostics",
    "fetch_failure_counts", "partial_salvage", "model_prompt_tokens",
    "model_completion_tokens", "model_total_tokens",
}


def _safe_agent_metadata(value):
    """Retain only bounded execution diagnostics, never provider bodies or paths."""
    if not isinstance(value, dict):
        return {}
    safe = {}
    for key in _SAFE_AGENT_METADATA_KEYS:
        if key not in value:
            continue
        item = value.get(key)
        if isinstance(item, (str, int, float, bool)) or item is None:
            safe[key] = item
        elif key == "missing_agents" and isinstance(item, list) and all(isinstance(v, str) for v in item):
            safe[key] = item[:20]
        elif key == "fetch_failure_counts" and isinstance(item, dict):
            safe[key] = {
                str(label): count for label, count in item.items()
                if isinstance(label, str) and isinstance(count, int) and count >= 0
            }
        elif key == "partial_salvage" and isinstance(item, dict):
            safe[key] = {
                str(label): count for label, count in item.items()
                if isinstance(label, str) and isinstance(count, int) and count >= 0
            }
        elif key == "source_diagnostics" and isinstance(item, list):
            safe[key] = [
                {
                    field: entry.get(field)
                    for field in ("source_id", "url", "quality_hint", "fetched", "fetch_error", "content_type")
                    if isinstance(entry.get(field), (str, bool)) or entry.get(field) is None
                }
                for entry in item[:20]
                if isinstance(entry, dict)
            ]
    diagnostics = value.get("attempt_diagnostics")
    if isinstance(diagnostics, list):
        safe_diagnostics = []
        for entry in diagnostics[:5]:
            if not isinstance(entry, dict):
                continue
            clean_entry = {
                key: entry.get(key) for key in (
                    "attempt", "category", "finish_reason", "prompt_tokens",
                    "completion_tokens", "total_tokens", "output_budget",
                    "field", "provenance_category", "provider_category",
                )
                if isinstance(entry.get(key), (str, int, float, bool)) or entry.get(key) is None
            }
            issues = entry.get("issues")
            if isinstance(issues, list):
                clean_entry["issues"] = [
                    {"field": issue.get("field"), "type": issue.get("type")}
                    for issue in issues[:10]
                    if isinstance(issue, dict)
                    and isinstance(issue.get("field"), str)
                    and isinstance(issue.get("type"), str)
                ]
            safe_diagnostics.append(clean_entry)
        safe["attempt_diagnostics"] = safe_diagnostics
    return safe


def safe_result(result):
    """Retain typed public evidence, drop arbitrary metadata/debug and private paths."""
    data = result.model_dump(mode="json")
    agent_metadata = [
        _safe_agent_metadata(agent.get("metadata"))
        for agent in data.get("agent_results", [])
    ]
    def clean(value):
        if isinstance(value, dict):
            def clean_item(key, item):
                if key == "metadata" and isinstance(item, dict):
                    # Keep the bounded application metadata needed to reopen a
                    # saved Research/Drafting result; never keep provider bodies.
                    return {
                        field: clean(item[field])
                        for field in _SAFE_OUTPUT_METADATA_KEYS
                        if field in item
                    }
                if key == "chunks" and isinstance(item, list):
                    return [{part: chunk[part] for part in ("id", "section", "location", "page") if part in chunk} for chunk in item]
                if key == "extracted_text":
                    return ""
                if key == "structured_records":
                    return None
                return clean(item)
            return {
                key: clean_item(key, value[key])
                for key in value
                if key not in {"storage_path", "raw_response", "raw_payload", "api_key", "authorization", "credentials", "debug"}
            }
        if isinstance(value, list): return [clean(v) for v in value]
        return value
    for agent in data["agent_results"]:
        if agent["output"]:
            try: agent["output"] = json.dumps(clean(json.loads(agent["output"])), ensure_ascii=False)
            except (ValueError, TypeError): pass
    # final_output can duplicate structured agent output.
    if data["final_output"]:
        try: data["final_output"] = json.dumps(clean(json.loads(data["final_output"])), ensure_ascii=False)
        except (ValueError, TypeError): pass
    cleaned = clean(data)
    for agent, metadata in zip(cleaned.get("agent_results", []), agent_metadata):
        agent["metadata"] = metadata
    return cleaned


class TaskStorage:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lease = open(str(self.path) + ".lock", "a")
        os.chmod(str(self.path) + ".lock", 0o600)
        try: fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lease.close()
            raise RuntimeError("Task database already owned by another backend process") from None
        with self.connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                self._lease.close()
                raise RuntimeError("Unsupported task database schema version")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS tasks(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, task_text TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending','running','completed','failed','needs_review')),
                    execution_status TEXT, review_status TEXT NOT NULL DEFAULT 'unreviewed'
                        CHECK(review_status IN ('unreviewed','reviewed','revision_required')),
                    review_note TEXT NOT NULL DEFAULT '', reviewed_at REAL,
                    attachments TEXT NOT NULL, result TEXT, error_summary TEXT);
                CREATE INDEX IF NOT EXISTS tasks_owner_created ON tasks(owner,created_at DESC);
                INSERT OR IGNORE INTO schema_migrations VALUES(1);
                PRAGMA user_version=1;
            """)
            columns={row[1] for row in db.execute('PRAGMA table_info(tasks)')}
            for name,kind in [('fulfilment','TEXT'),('finished_at','REAL'),('operational','TEXT')]:
                if name not in columns:db.execute(f'ALTER TABLE tasks ADD COLUMN {name} {kind}')
            db.execute("UPDATE tasks SET status='failed', execution_status='interrupted', error_summary='Execution interrupted by backend shutdown; submit a new task to retry.', updated_at=? WHERE status IN ('pending','running')", (time.time(),))
        os.chmod(self.path, 0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    def close(self):
        self._lease.close()

    def prune(self):
        with self.connect() as db:
            db.execute("DELETE FROM tasks WHERE created_at < ? AND status NOT IN ('pending','running')", (time.time()-RETENTION,))

    def create(self, scope, text, attachments):
        self.prune()
        identifier, now = secrets.token_hex(16), time.time()
        with self.connect() as db:
            db.execute("INSERT INTO tasks(id,owner,task_text,created_at,updated_at,status,attachments) VALUES(?,?,?,?,?,'pending',?)",
                       (identifier, owner(scope), text, now, now, json.dumps(attachments)))
        return identifier

    def running(self, identifier):
        with self.connect() as db:
            return db.execute("UPDATE tasks SET status='running',updated_at=? WHERE id=? AND status='pending'", (time.time(), identifier)).rowcount == 1

    def fail(self, identifier, summary, *, pending_only=False):
        with self.connect() as db:
            db.execute("UPDATE tasks SET status='failed', execution_status='error',error_summary=?,updated_at=?,finished_at=? WHERE id=? AND status IN " + ("('pending')" if pending_only else "('pending','running')"), (summary,time.time(),time.time(),identifier))

    def finish(self, identifier, result):
        data = safe_result(result)
        execution = data['orchestration_status']
        status = 'failed' if execution == 'error' or data['errors'] else 'needs_review' if execution != 'success' or data['human_review_required'] else 'completed'
        from app.services.fulfilment import assess
        now=time.time()
        with self.connect() as db:
            row=db.execute('SELECT task_text FROM tasks WHERE id=?',(identifier,)).fetchone()
            outcome=assess(row[0] if row else '',data)
            duration=(data.get('safe_execution_metadata') or {}).get('workflow_duration_ms')
            categories={}
            for warning in data.get('warnings',[]):
                category='coverage' if any(w in warning.lower() for w in ('truncat','section','extract','page','text')) else 'evidence' if any(w in warning.lower() for w in ('source','evidence','verif')) else 'review'
                categories[category]=categories.get(category,0)+1
            for error in data.get('errors',[]):
                categories['execution_error']=categories.get('execution_error',0)+1
                categories[error.get('code','execution_error')]=categories.get(error.get('code','execution_error'),0)+1
            operational={'executed_agents':(data.get('safe_execution_metadata') or {}).get('executed_agents',[a['agent'] for a in data.get('agent_results',[]) if a.get('status') in ('success','error')]),'selected_agents':(data.get('route') or {}).get('agents',[]),'duration_ms':duration,'categories':categories}
            summary='; '.join(
                f"{error.get('code','execution_error')}: {error['message']}"
                + (f" (ref {error['diagnostic_id']})" if error.get('diagnostic_id') else '')
                for error in data['errors']
            ) or None
            if summary and len(summary)>500:summary=summary[:497]+'...'
            db.execute("UPDATE tasks SET status=?,execution_status=?,updated_at=?,result=?,error_summary=?,fulfilment=?,finished_at=?,operational=? WHERE id=? AND status='running'",(status,execution,now,json.dumps(data),summary,json.dumps(outcome),now,json.dumps(operational),identifier))

    @staticmethod
    def public(row, detail=False):
        data = dict(row)
        data.pop('owner')
        result = json.loads(data.pop('result') or 'null')
        data['route'] = result.get('route') if result else None
        data['attachments'] = json.loads(data['attachments'])
        from app.services.fulfilment import assess
        from app.services.query_fulfilment import assess_query_fulfilment
        stored_fulfilment=json.loads(data.get('fulfilment') or 'null') or (assess(data['task_text'],{'orchestration_status':'error','errors':[]}) if data['status']=='failed' else None if data['status'] in ('pending','running') else assess(data['task_text'],None))
        # Historical records keep their stored fulfilment status. Request-shape
        # checks are derived read-only from the saved result so old exports gain
        # the same reader-facing safeguards without rewriting history.
        if stored_fulfilment and result and detail and 'query_fulfilment' not in stored_fulfilment:
            stored_fulfilment=dict(stored_fulfilment)
            try:stored_fulfilment['query_fulfilment']=assess_query_fulfilment(data['task_text'],result,stored_fulfilment)
            except Exception:stored_fulfilment['query_fulfilment']={'status':'unmet','issues':['Request fulfilment could not be checked safely.'],'checks':[],'legal_specifics':[],'contradictions':[],'stage_summary':{},'copy_ready_email_safe':False,'official_sources_retrieved':0,'delivered_format':'unknown','requested_format':'general'}
        data['fulfilment']=stored_fulfilment
        data['operational']=json.loads(data.get('operational') or '{}')
        if detail: data['result'] = result
        return data

    def get(self, scope, identifier):
        self.prune()
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=? AND owner=?", (identifier,owner(scope))).fetchone()
        return self.public(row, True) if row else None

    def list(self, scope, *, page=1, page_size=20, search='', status=None, outcome=None, since=None, until=None):
        self.prune()
        clauses, args = ['owner=?'], [owner(scope)]
        if search:
            # A canonical Task ID is an exact lookup; request text stays a
            # case-insensitive substring search. Neither changes ownership scope.
            clauses.append("(instr(lower(task_text),lower(?))>0 OR id=?)")
            args.extend([search, search.strip().lower()])
        if status: clauses.append('status=?'); args.append(status)
        if outcome: clauses.append("COALESCE(json_extract(fulfilment,'$.status'),CASE WHEN status='failed' THEN 'failed' ELSE 'unverified' END)=?");args.append(outcome)
        if since is not None: clauses.append('created_at>=?'); args.append(since)
        if until is not None: clauses.append('created_at<?'); args.append(until)
        where = ' AND '.join(clauses)
        with self.connect() as db:
            total = db.execute('SELECT count(*) FROM tasks WHERE '+where,args).fetchone()[0]
            rows = db.execute('SELECT * FROM tasks WHERE '+where+' ORDER BY created_at DESC,id LIMIT ? OFFSET ?',[*args,page_size,(page-1)*page_size]).fetchall()
        return dict(items=[self.public(r) for r in rows],total=total,page=page,page_size=page_size)

    def summary(self, scope):
        self.prune()
        with self.connect() as db:
            rows = db.execute('SELECT status,count(*) FROM tasks WHERE owner=? GROUP BY status',(owner(scope),)).fetchall()
        counts = {s:0 for s in STATUSES}
        counts.update({r[0]:r[1] for r in rows})
        return dict(total=sum(counts.values()),in_progress=counts['pending']+counts['running'],**counts)

    def review(self, scope, identifier, status, note):
        with self.connect() as db:
            row = db.execute('SELECT execution_status,status FROM tasks WHERE id=? AND owner=?',(identifier,owner(scope))).fetchone()
            if not row: return 'missing'
            if row[1] == 'failed' or row[0] not in ('success','blocked','outside_scope'): return 'conflict'
            if status == 'reviewed' and row[0] != 'success': return 'conflict'
            db.execute('UPDATE tasks SET review_status=?,review_note=?,reviewed_at=?,updated_at=?,status=? WHERE id=? AND owner=?',
                (status,note,time.time(),time.time(),'completed' if status=='reviewed' else 'needs_review',identifier,owner(scope)))
        return 'ok'

    def delivery(self,identifier,error=None):
        from app.services.fulfilment import assess
        with self.connect() as db:
            row=db.execute('SELECT task_text,result FROM tasks WHERE id=?',(identifier,)).fetchone()
            if row and row['result']:db.execute('UPDATE tasks SET fulfilment=? WHERE id=?',(json.dumps(assess(row['task_text'],json.loads(row['result']),artifact_error=error)),identifier))

    @staticmethod
    def _safe_json(value, default):
        if not value:
            return default
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return default
        return parsed if isinstance(parsed, type(default)) else default

    def _intelligence_rows(self, scope, *, since=None, until=None):
        clauses = ['owner=?']
        args = [owner(scope)]
        if since is not None:
            clauses.append('created_at>=?'); args.append(since)
        if until is not None:
            clauses.append('created_at<?'); args.append(until)
        with self.connect() as db:
            rows = db.execute(
                'SELECT id,task_text,created_at,status,execution_status,attachments,result,fulfilment,operational,error_summary '
                'FROM tasks WHERE ' + ' AND '.join(clauses) + ' ORDER BY created_at DESC,id LIMIT 10001',
                args,
            ).fetchall()
        truncated = len(rows) > 10000
        return rows[:10000], truncated

    @staticmethod
    def _document_outputs(result):
        for agent in result.get('agent_results', []) if isinstance(result, dict) else []:
            if not isinstance(agent, dict) or agent.get('agent') != 'document':
                continue
            output = agent.get('output')
            if not isinstance(output, str):
                continue
            try:
                value = json.loads(output)
            except (ValueError, TypeError):
                continue
            if isinstance(value, dict):
                yield value

    @staticmethod
    def _task_outcome(status, fulfilment):
        value = fulfilment.get('status') if isinstance(fulfilment, dict) else None
        if value in ('completed', 'partial', 'unable_to_answer', 'failed'):
            return value
        return 'failed' if status == 'failed' else 'unverified'

    def document_usage(self, scope):
        """Derive per-upload processing states from retained task records.

        This is a read-only projection. It never changes task or upload data.
        """
        rows, _ = self._intelligence_rows(scope)
        usage = {}
        for row in rows:
            attachments = self._safe_json(row['attachments'], [])
            result = self._safe_json(row['result'], {})
            for item in attachments:
                if not isinstance(item, dict) or not item.get('id'):
                    continue
                entry = usage.setdefault(item['id'], {
                    'task_ids': set(), 'filenames': set(), 'media_types': set(),
                    'size_bytes': set(), 'uploaded_at': [], 'extracted': False,
                    'retrieved': False, 'cited': False, 'extraction_error_codes': set(),
                })
                entry['task_ids'].add(row['id'])
                if item.get('filename'): entry['filenames'].add(item['filename'])
                if item.get('media_type'): entry['media_types'].add(item['media_type'])
                if isinstance(item.get('size_bytes'), int): entry['size_bytes'].add(item['size_bytes'])
                if isinstance(item.get('created_at'), (int, float)): entry['uploaded_at'].append(item['created_at'])
            for output in self._document_outputs(result):
                sources = {source.get('id'): source for source in output.get('sources', []) if isinstance(source, dict) and source.get('id')}
                evidence_ids = set()
                reasoning = output.get('reasoning')
                if isinstance(reasoning, dict):
                    for evidence in reasoning.get('evidence', []):
                        if isinstance(evidence, dict) and evidence.get('source_id'):
                            evidence_ids.add(evidence['source_id'])
                for source_id, source in sources.items():
                    entry = usage.get(source_id)
                    if entry is None:
                        continue
                    entry['extracted'] = True
                    coverage = source.get('coverage') if isinstance(source.get('coverage'), dict) else {}
                    if coverage.get('selected_ids'):
                        entry['retrieved'] = True
                    if source_id in evidence_ids:
                        entry['cited'] = True
                for failure in output.get('extraction_errors', []):
                    if isinstance(failure, dict) and failure.get('id') in usage:
                        usage[failure['id']]['extraction_error_codes'].add(str(failure.get('code') or 'extraction_failed'))
        for entry in usage.values():
            entry['task_ids'] = sorted(entry['task_ids'])
            entry['filenames'] = sorted(entry['filenames'])
            entry['media_types'] = sorted(entry['media_types'])
            entry['size_bytes'] = sorted(entry['size_bytes'])
            entry['uploaded_at'] = min(entry['uploaded_at']) if entry['uploaded_at'] else None
            entry['extraction_error_codes'] = sorted(entry['extraction_error_codes'])
        return usage

    def intelligence(self, scope, *, since=None, until=None, current_documents=None):
        """Aggregate recorded intelligence and provenance for one browser scope.

        Definitions are intentionally explicit: every value is derived from the
        retained task result, fulfilment record, attachment metadata, or the
        current upload store. No metric is backfilled or inferred.
        """
        from app.schemas.classification import (
            Beneficiary, ClassificationResult, ExecutionComplexity,
            InformationDependency, Recurrence, Trigger,
        )
        from collections import Counter, defaultdict

        rows, truncated = self._intelligence_rows(scope, since=since, until=until)
        total = len(rows)
        route_agents = ('document', 'research', 'drafting')
        route_combinations = [
            (), ('document',), ('research',), ('drafting',),
            ('document', 'research'), ('document', 'drafting'),
            ('research', 'drafting'), ('document', 'research', 'drafting'),
        ]
        combo_key = lambda agents: '+'.join(agents) if agents else 'none'
        selected_combo = Counter()
        executed_combo = Counter()
        selected_outcomes = defaultdict(Counter)
        executed_outcomes = defaultdict(Counter)
        agent_usage = {agent: {'selected': 0, 'executed': 0, 'success': 0, 'error': 0, 'blocked': 0, 'skipped': 0, 'outcomes': Counter()} for agent in route_agents}
        fulfilments = Counter()
        dimensions = {
            'trigger': {v.value: 0 for v in Trigger},
            'recurrence': {v.value: 0 for v in Recurrence},
            'information_dependency': {v.value: 0 for v in InformationDependency},
            'beneficiary': {v.value: 0 for v in Beneficiary},
            'execution_complexity': {v.value: 0 for v in ExecutionComplexity},
        }
        classified = 0
        classification_missing = 0
        attention = []
        traces = []
        unique_attachments = {}
        extracted_ids = set()
        retrieved_ids = set()
        cited_ids = set()
        document_failures = Counter()
        document_agent_failures = Counter()
        multi_file_tasks = 0
        agent_attempted = 0
        agent_successful = 0
        agent_errors = 0
        agent_unknown = 0
        excluded_blocked = 0
        excluded_skipped = 0
        executed_workflows = 0
        multi_agent_workflows = 0
        duration_samples = []
        duration_missing = 0
        duration_excluded_unexecuted = 0
        duration_excluded_in_progress = 0

        def measured_ms(value):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            if not math.isfinite(value) or value < 0:
                return None
            return float(value)

        for row in rows:
            result = self._safe_json(row['result'], {})
            fulfilment = self._safe_json(row['fulfilment'], {})
            operational = self._safe_json(row['operational'], {})
            outcome = self._task_outcome(row['status'], fulfilment)
            fulfilments[outcome] += 1
            attachments = self._safe_json(row['attachments'], [])
            if len(attachments) >= 2:
                multi_file_tasks += 1
            attachment_ids = set()
            for item in attachments:
                if not isinstance(item, dict) or not item.get('id'):
                    continue
                attachment_ids.add(item['id'])
                unique_attachments.setdefault(item['id'], item)
            classification = result.get('classification') if isinstance(result, dict) else None
            classification_value = None
            if isinstance(classification, dict):
                try:
                    classification_value = ClassificationResult.model_validate(classification).model_dump(mode='json')
                    classified += 1
                    for key in dimensions:
                        value = classification_value.get(key)
                        if value in dimensions[key]:
                            dimensions[key][value] += 1
                except Exception:
                    classification_missing += 1
            else:
                classification_missing += 1

            route = result.get('route') if isinstance(result, dict) else None
            route = route if isinstance(route, dict) else {}
            selected = [agent for agent in route_agents if agent in (route.get('agents') or [])]
            metadata = result.get('safe_execution_metadata') if isinstance(result, dict) else {}
            metadata = metadata if isinstance(metadata, dict) else {}
            executed = [agent for agent in route_agents if agent in (metadata.get('executed_agents') or [])]
            if not executed:
                executed = [agent for agent in route_agents if agent in (operational.get('executed_agents') or [])]
            selected_combo[combo_key(tuple(selected))] += 1
            executed_combo[combo_key(tuple(executed))] += 1
            selected_outcomes[combo_key(tuple(selected))][outcome] += 1
            executed_outcomes[combo_key(tuple(executed))][outcome] += 1
            for agent in selected:
                agent_usage[agent]['selected'] += 1
                agent_usage[agent]['outcomes'][outcome] += 1
            for agent in executed:
                agent_usage[agent]['executed'] += 1

            agent_statuses = defaultdict(list)
            for agent_result in (result.get('agent_results') or []) if isinstance(result, dict) else []:
                if not isinstance(agent_result, dict):
                    continue
                agent = agent_result.get('agent')
                if agent not in agent_usage:
                    continue
                status = agent_result.get('status')
                if status in ('success', 'error', 'blocked', 'skipped'):
                    agent_usage[agent][status] += 1
                    agent_statuses[agent].append(status)

            # Attempted means the agent actually ran. A status of blocked or
            # skipped, with no success/error evidence, is not an execution.
            attempted_agents = set()
            for agent in set(executed) | set(agent_statuses):
                statuses = agent_statuses.get(agent, [])
                if statuses and all(status in ('blocked', 'skipped') for status in statuses):
                    continue
                if agent in executed or any(status in ('success', 'error') for status in statuses):
                    attempted_agents.add(agent)
            for agent, statuses in agent_statuses.items():
                if statuses and all(status in ('blocked', 'skipped') for status in statuses):
                    excluded_blocked += statuses.count('blocked')
                    excluded_skipped += statuses.count('skipped')
            agent_attempted += len(attempted_agents)
            for agent in attempted_agents:
                statuses = agent_statuses.get(agent, [])
                if 'success' in statuses:
                    agent_successful += 1
                elif 'error' in statuses:
                    agent_errors += 1
                else:
                    agent_unknown += 1
            if attempted_agents:
                executed_workflows += 1
                if len(attempted_agents) >= 2:
                    multi_agent_workflows += 1

            if row['status'] in ('pending', 'running'):
                duration_excluded_in_progress += 1
            elif not attempted_agents:
                duration_excluded_unexecuted += 1
            else:
                duration_value = measured_ms(metadata.get('workflow_duration_ms'))
                if duration_value is None:
                    duration_value = measured_ms(operational.get('duration_ms'))
                if duration_value is None:
                    duration_missing += 1
                else:
                    duration_samples.append(duration_value)

            for output in self._document_outputs(result):
                for source in output.get('sources', []):
                    if not isinstance(source, dict) or source.get('id') not in attachment_ids:
                        continue
                    source_id = source['id']
                    extracted_ids.add(source_id)
                    coverage = source.get('coverage') if isinstance(source.get('coverage'), dict) else {}
                    if coverage.get('selected_ids'):
                        retrieved_ids.add(source_id)
                    reasoning = output.get('reasoning') if isinstance(output.get('reasoning'), dict) else {}
                    if any(isinstance(item, dict) and item.get('source_id') == source_id for item in reasoning.get('evidence', [])):
                        cited_ids.add(source_id)
                for failure in output.get('extraction_errors', []):
                    if isinstance(failure, dict):
                        document_failures[str(failure.get('code') or 'extraction_failed')] += 1

            errors = result.get('errors') if isinstance(result, dict) else []
            errors = errors if isinstance(errors, list) else []
            for error in errors:
                if isinstance(error, dict) and error.get('stage') == 'document':
                    document_agent_failures[str(error.get('code') or 'document_failed')] += 1

            if outcome in ('failed', 'partial', 'unable_to_answer'):
                primary = next((error for error in errors if isinstance(error, dict)), None)
                agent_error = next((item for item in (result.get('agent_results') or []) if isinstance(item, dict) and item.get('status') == 'error'), None) if isinstance(result, dict) else None
                issue = None
                if isinstance(fulfilment, dict) and fulfilment.get('issues'):
                    issue = str(fulfilment['issues'][0])[:240]
                attention.append({
                    'task_id': row['id'],
                    'created_at': row['created_at'],
                    'task_status': row['status'],
                    'execution_status': row['execution_status'],
                    'outcome': outcome,
                    'stage': (primary or {}).get('stage') or ('agent' if agent_error else 'fulfilment'),
                    'agent': (primary or {}).get('agent') or (agent_error or {}).get('agent'),
                    'category': (primary or {}).get('code') or ('agent_error' if agent_error else f'{outcome}_fulfilment'),
                    'summary': (primary or {}).get('message') or issue or 'Review the saved task and its fulfilment record.',
                })

            route_reasoning = route.get('reasoning') if isinstance(route.get('reasoning'), str) else None
            agent_records = []
            for item in (result.get('agent_results') or []) if isinstance(result, dict) else []:
                if not isinstance(item, dict):
                    continue
                agent_records.append({
                    'agent': item.get('agent'),
                    'status': item.get('status'),
                    'error': (str(item.get('error'))[:300] if item.get('error') else None),
                })
            task_text = row['task_text']
            text_truncated = len(task_text) > 4000
            traces.append({
                'task_id': row['id'],
                'created_at': row['created_at'],
                'task_text': task_text[:4000],
                'task_text_truncated': text_truncated,
                'classification': classification_value,
                'route': {
                    'agents': selected,
                    'reasoning': route_reasoning,
                    'router_version': route.get('router_version'),
                } if route else None,
                'executed_agents': executed,
                'agent_results': agent_records,
                'fulfilment': outcome,
                'task_status': row['status'],
                'execution_status': row['execution_status'],
                'final_output_available': bool(result.get('final_output')) if isinstance(result, dict) else False,
            })

        duration_median = statistics.median(duration_samples) if duration_samples else None
        success_rate = (agent_successful / agent_attempted) if agent_attempted else None
        multi_agent_proportion = (multi_agent_workflows / executed_workflows) if executed_workflows else None

        current = current_documents if isinstance(current_documents, list) else []
        for item in current:
            if not isinstance(item, dict) or not item.get('id'):
                continue
            unique_attachments.setdefault(item['id'], item)

        extension_counts = Counter()
        for item in unique_attachments.values():
            name = item.get('filename') or ''
            extension = name.rsplit('.', 1)[-1].lower() if '.' in name else 'unknown'
            extension_counts[extension] += 1

        selected_list = []
        executed_list = []
        for combo in route_combinations:
            key = combo_key(combo)
            outcomes = selected_outcomes[key]
            selected_list.append({
                'agents': list(combo), 'key': key, 'count': selected_combo[key],
                'outcomes': {name: outcomes[name] for name in ('completed', 'partial', 'unable_to_answer', 'failed', 'unverified')},
            })
            executed_outcomes_value = executed_outcomes[key]
            executed_list.append({
                'agents': list(combo), 'key': key, 'count': executed_combo[key],
                'outcomes': {name: executed_outcomes_value[name] for name in ('completed', 'partial', 'unable_to_answer', 'failed', 'unverified')},
            })

        definitions = {
            'tasks_classified': {'definition': 'Tasks with a stored TRIBE classification valid across all five dimensions.', 'denominator': 'All tasks in the selected date range.', 'source': 'tasks.result.classification', 'historical': 'Supported by saved task results.'},
            'agent_execution_success': {'definition': 'Successful agent executions divided by attempted agent executions across Document, Research and Drafting. Attempted means the capability actually ran; skipped and blocked agents that never executed are excluded.', 'denominator': 'Attempted agent executions in the selected date range.', 'source': 'tasks.result.safe_execution_metadata.executed_agents / tasks.result.agent_results[].status', 'historical': 'Measures technical execution reliability only. It is not task fulfilment, output quality or legal correctness.'},
            'multi_agent_workflows': {'definition': 'Tasks with at least two attempted agent executions across distinct capabilities. Selected but unexecuted agents are not counted.', 'denominator': 'Executed workflows (tasks with at least one attempted agent execution) in the selected date range.', 'source': 'tasks.result.safe_execution_metadata.executed_agents / tasks.result.agent_results[].status', 'historical': 'Counts execution breadth, not route correctness or task fulfilment.'},
            'median_execution_time': {'definition': 'Median recorded workflow duration across terminal tasks that actually executed at least one agent.', 'denominator': 'Eligible terminal workflows with a valid recorded duration in the selected date range.', 'source': 'tasks.result.safe_execution_metadata.workflow_duration_ms, falling back to tasks.operational.duration_ms', 'historical': 'Pending, running, unexecuted and records without a valid duration are excluded and reported separately.'},
            'tasks_fulfilled': {'definition': 'Tasks whose stored fulfilment assessment is Completed. Agent execution success alone is not counted.', 'denominator': 'All tasks in the selected date range.', 'source': 'tasks.fulfilment.status', 'historical': 'Older records without fulfilment are shown as unverified, not completed.'},
            'documents_processed': {'definition': 'Unique attachment IDs with a successful Document extraction in the selected task records. Accepted uploads are not counted.', 'denominator': 'Unique attachment IDs referenced by tasks in the selected range.', 'source': 'tasks.result.agent_results[document].sources', 'historical': 'Supported where the Document output was retained.'},
            'needs_attention': {'definition': 'Tasks with stored fulfilment Failed, Partial or Unable to Answer.', 'denominator': 'All tasks in the selected date range.', 'source': 'tasks.fulfilment.status / tasks.status', 'historical': 'A failed task status is used only when no fulfilment record exists.'},
            'tribe': {'definition': 'Counts of exact implemented TRIBE label values.', 'denominator': 'Tasks with a valid five-dimension classification.', 'source': 'tasks.result.classification', 'historical': 'Missing or invalid classifications are reported separately.'},
            'routes': {'definition': 'Selected combinations come from the recorded Router v0.4 decision. Executed combinations come from recorded attempted agents.', 'denominator': 'All tasks in the selected date range.', 'source': 'tasks.result.route.agents / safe_execution_metadata.executed_agents', 'historical': 'Execution does not prove correct selection or successful fulfilment.'},
            'documents': {'definition': 'Accepted = unique attachment IDs in retained tasks plus current uploads; Extracted/Retrieved/Cited are progressively stricter Document outputs.', 'denominator': 'Unique accepted attachment IDs.', 'source': 'tasks.attachments + tasks.result Document output + current upload store', 'historical': 'A file accepted outside retained task records and no longer in the 24-hour store cannot be reconstructed.'},
        }

        return {
            'generated_at': time.time(),
            'range': {'since': since, 'until': until, 'timezone': 'UTC'},
            'sample_size': total,
            'truncated': truncated,
            'retention_days': RETENTION // 86400,
            'kpis': {
                'tasks_classified': {'value': classified, 'denominator': total, 'missing': classification_missing},
                'agent_execution_success': {
                    'value': agent_successful,
                    'successful': agent_successful,
                    'attempted': agent_attempted,
                    'rate': success_rate,
                    'errors': agent_errors,
                    'unknown': agent_unknown,
                    'excluded_blocked': excluded_blocked,
                    'excluded_skipped': excluded_skipped,
                },
                'multi_agent_workflows': {
                    'value': multi_agent_workflows,
                    'executed_workflows': executed_workflows,
                    'proportion': multi_agent_proportion,
                },
                'median_execution_time': {
                    'value': duration_median,
                    'eligible': len(duration_samples),
                    'missing': duration_missing,
                    'excluded_unexecuted': duration_excluded_unexecuted,
                    'excluded_in_progress': duration_excluded_in_progress,
                    'unit': 'ms',
                },
                'tasks_fulfilled': {'value': fulfilments['completed'], 'denominator': total, 'unverified': fulfilments['unverified'], 'partial': fulfilments['partial'], 'failed': fulfilments['failed'], 'unable_to_answer': fulfilments['unable_to_answer']},
                'documents_processed': {'value': len(extracted_ids), 'accepted': len(unique_attachments), 'extracted': len(extracted_ids), 'retrieved': len(retrieved_ids), 'cited': len(cited_ids)},
                'needs_attention': {'value': fulfilments['failed'] + fulfilments['partial'] + fulfilments['unable_to_answer'], 'failed': fulfilments['failed'], 'partial': fulfilments['partial'], 'unable_to_answer': fulfilments['unable_to_answer']},
            },
            'tribe': {
                'denominator': classified,
                'missing': classification_missing,
                'dimensions': [
                    {'key': key, 'labels': [{'label': label, 'count': count, 'percentage': (count / classified) if classified else None} for label, count in counts.items()]}
                    for key, counts in dimensions.items()
                ],
            },
            'fulfilment': {'denominator': total, 'counts': {name: fulfilments[name] for name in ('completed', 'partial', 'unable_to_answer', 'failed', 'unverified')}},
            'routes': {'selected_combinations': selected_list, 'executed_combinations': executed_list, 'agents': {agent: {'selected': value['selected'], 'executed': value['executed'], 'success': value['success'], 'error': value['error'], 'blocked': value['blocked'], 'skipped': value['skipped'], 'outcomes': {name: value['outcomes'][name] for name in ('completed', 'partial', 'unable_to_answer', 'failed', 'unverified')}} for agent, value in agent_usage.items()}},
            'attention': attention[:10],
            'traces': traces[:30],
            'documents': {
                'accepted': len(unique_attachments),
                'extracted': len(extracted_ids),
                'retrieved': len(retrieved_ids),
                'cited': len(cited_ids),
                'units': 'unique attachment IDs',
                'subset_checks': {
                    'accepted_not_extracted': len(set(unique_attachments) - extracted_ids),
                    'extracted_not_accepted': len(extracted_ids - set(unique_attachments)),
                    'retrieved_not_extracted': len(retrieved_ids - extracted_ids),
                    'cited_not_extracted': len(cited_ids - extracted_ids),
                    'cumulative_valid': bool(extracted_ids <= set(unique_attachments) and retrieved_ids <= extracted_ids and cited_ids <= extracted_ids),
                },
                'current_store_count': len(current),
                'multi_file_tasks': multi_file_tasks,
                'file_types': [{'label': label, 'count': count} for label, count in sorted(extension_counts.items())],
                'processing_failures': [{'label': label, 'count': count} for label, count in sorted(document_failures.items())],
                'agent_failures': [{'label': label, 'count': count} for label, count in sorted(document_agent_failures.items())],
            },
            'definitions': definitions,
        }

    def analytics(self,scope,*,since=None,until=None):
        self.prune();clauses=['owner=?'];args=[owner(scope)]
        if since is not None:clauses.append('created_at>=?');args.append(since)
        if until is not None:clauses.append('created_at<?');args.append(until)
        where=' AND '.join(clauses)
        with self.connect() as db:
            total=db.execute('SELECT COUNT(*) FROM tasks WHERE '+where,args).fetchone()[0]
            rows=db.execute('SELECT created_at,status,execution_status,review_status,fulfilment,operational FROM tasks WHERE '+where+' ORDER BY created_at DESC LIMIT 10000',args).fetchall()
        from collections import Counter
        outcomes=Counter();daily=Counter();agents=Counter();categories=Counter();reviews=Counter();duration=Counter();duration_samples=0
        for row in rows:
            outcome=(json.loads(row['fulfilment']) if row['fulfilment'] else {}).get('status') or ('failed' if row['status']=='failed' else 'in_progress' if row['status'] in ('running','pending') else 'unverified')
            outcomes[outcome]+=1;daily[time.strftime('%Y-%m-%d',time.gmtime(row['created_at']))]+=1;reviews[row['review_status'] if row['execution_status'] in ('success','blocked','outside_scope') and row['status']!='failed' else 'not_reviewable']+=1
            operational=json.loads(row['operational'] or '{}')
            if row['status']=='failed' and not operational.get('categories'):categories['execution_error']+=1
            agents.update(operational.get('executed_agents',[]));categories.update(operational.get('categories',{}))
            ms=operational.get('duration_ms')
            if isinstance(ms,(int,float)) and ms>=0:duration['<10s' if ms<10000 else '10–30s' if ms<30000 else '30–60s' if ms<60000 else '≥60s']+=1;duration_samples+=1
        if daily:
            from calendar import timegm
            first=timegm(time.strptime(min(daily),'%Y-%m-%d'));last=timegm(time.strptime(max(daily),'%Y-%m-%d'))
            for offset in range(min(31,int((last-first)/86400)+1)):daily.setdefault(time.strftime('%Y-%m-%d',time.gmtime(first+offset*86400)),0)
        serial=lambda values:[{'label':key,'count':value} for key,value in sorted(values.items())]
        return dict(sample_size=len(rows),matching_records=total,truncated=total>len(rows),retention_days=30,timezone='UTC',outcomes=serial(outcomes),daily=serial(daily),capabilities=serial(agents),issues=serial(categories),reviews=serial(reviews),duration=serial(duration),duration_sample_size=duration_samples,interpretation='Fulfilment and review records are operational indicators, not accuracy or correctness measures.')
