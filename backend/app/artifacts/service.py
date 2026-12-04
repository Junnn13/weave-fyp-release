"""Private, bounded artifact rendering downstream of saved agent execution."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from .content import ArtifactError, FORMATS, infer_format, normalise, recipient

SLOTS=threading.BoundedSemaphore(2)
TTL=86400
MAX_BYTES=5_000_000

class ArtifactService:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS artifacts(
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, owner TEXT NOT NULL,
                format TEXT NOT NULL, filename TEXT NOT NULL, mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, source_hash TEXT NOT NULL,
                created_at REAL NOT NULL, expires_at REAL NOT NULL, data BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS artifacts_owner ON artifacts(owner,task_id);
                CREATE TABLE IF NOT EXISTS artifact_deliveries(task_id TEXT PRIMARY KEY, owner TEXT NOT NULL, format TEXT NOT NULL, error TEXT);''')
            db.execute("UPDATE artifact_deliveries SET error='render_interrupted' WHERE error='rendering'")
        os.chmod(self.path,0o600)

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=15);db.row_factory=sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        try:
            with db:yield db
        finally:db.close()

    def owner(self,scope):
        if not re.fullmatch('[a-f0-9]{64}',scope or ''):raise ArtifactError('not_found')
        return hashlib.sha256(scope.encode()).hexdigest()

    def cleanup(self):
        with self.connect() as db:
            db.execute('DELETE FROM artifacts WHERE expires_at<=?',(time.time(),))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
                db.execute('DELETE FROM artifacts WHERE task_id NOT IN (SELECT id FROM tasks)')
                db.execute('DELETE FROM artifact_deliveries WHERE task_id NOT IN (SELECT id FROM tasks)')

    def metadata(self,row):
        return {key:row[key] for key in ('id','task_id','format','filename','mime_type','size_bytes','sha256','created_at','expires_at')}

    def list(self,scope,task_id):
        self.cleanup();owner=self.owner(scope)
        with self.connect() as db:
            rows=db.execute('SELECT * FROM artifacts WHERE owner=? AND task_id=? ORDER BY created_at',(owner,task_id)).fetchall()
            state=db.execute('SELECT format,error FROM artifact_deliveries WHERE owner=? AND task_id=?',(owner,task_id)).fetchone()
        items=[]
        for row in rows:
            item=self.metadata(row)
            if row['format']=='email':
                from email.parser import BytesParser
                from email import policy
                from email.header import decode_header,make_header
                message=BytesParser(policy=policy.default).parsebytes(bytes(row['data']))
                notes=''
                encoded_notes=message['X-Weave-Verification-Notes-B64']
                if encoded_notes:
                    try:
                        import base64
                        notes=base64.urlsafe_b64decode(str(encoded_notes).encode('ascii')).decode('utf-8')
                    except Exception:notes='Verification notes could not be decoded; open the saved task result.'
                elif message['X-Weave-Verification-Notes']:
                    try:notes=str(make_header(decode_header(str(message['X-Weave-Verification-Notes']))))
                    except Exception:notes='Verification notes could not be decoded; open the saved task result.'
                item['email_draft']={'subject':str(message['Subject']),'to':str(message['To']) if message['To'] else None,'body':message.get_content(),'verification_notes':notes,'sent':False}
            items.append(item)
        return {'artifacts':items,'delivery':dict(state) if state else None}

    def render(self,model,kind,to):
        if not SLOTS.acquire(blocking=False):raise ArtifactError('render_busy')
        try:
            with tempfile.TemporaryDirectory(prefix='weave-artifact-') as directory:
                try:
                    result=subprocess.run([sys.executable,'-I',str(Path(__file__).with_name('worker.py'))],input=json.dumps({'model':model,'format':kind,'to':to},ensure_ascii=False).encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15,env={'TMPDIR':directory,'PATH':os.defpath,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'},cwd=directory)
                except subprocess.TimeoutExpired:raise ArtifactError('render_timeout') from None
                if result.returncode:
                    try:code=json.loads(result.stdout)['error']
                    except (ValueError,KeyError,TypeError):code='render_failed'
                    raise ArtifactError(code)
                if not result.stdout or len(result.stdout)>MAX_BYTES:raise ArtifactError('output_limit')
                return result.stdout
        finally:SLOTS.release()

    def generate(self,scope,record,kind,filename=None,email_to=None):
        try:return self._generate(scope,record,kind,filename,email_to)
        except ArtifactError as exc:
            with self.connect() as db:db.execute('INSERT OR REPLACE INTO artifact_deliveries VALUES(?,?,?,?)',(record['id'],self.owner(scope),kind,exc.code))
            raise

    def _generate(self,scope,record,kind,filename=None,email_to=None):
        owner=self.owner(scope);kind=infer_format(record['task_text'],kind);to=recipient(email_to)
        extension,mime=FORMATS[kind]
        if filename is None:filename='weave-'+record['id'][:8]+'.'+extension
        if not isinstance(filename,str) or len(filename)>100 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _.-]*\.'+extension,filename) or '..' in filename:raise ArtifactError('invalid_filename')
        from app.services.fulfilment import assess
        presentation={**record,'fulfilment':assess(record['task_text'],record.get('result'))} if record.get('fulfilment') else record
        model=normalise(presentation);source_hash=hashlib.sha256(json.dumps([model,kind,to,filename],sort_keys=True).encode()).hexdigest()
        self.cleanup()
        with self.connect() as db:
            old=db.execute('SELECT * FROM artifacts WHERE owner=? AND task_id=? AND source_hash=?',(owner,record['id'],source_hash)).fetchone()
            if old:return self.metadata(old)
        with self.connect() as db:db.execute('INSERT OR REPLACE INTO artifact_deliveries VALUES(?,?,?,?)',(record['id'],owner,kind,'rendering'))
        try:raw=self.render(model,kind,to)
        except ArtifactError as exc:
            with self.connect() as db:db.execute('INSERT OR REPLACE INTO artifact_deliveries VALUES(?,?,?,?)',(record['id'],owner,kind,exc.code))
            raise
        if not raw or len(raw)>MAX_BYTES:raise ArtifactError('output_limit')
        now=time.time();identifier=secrets.token_hex(16)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT * FROM artifacts WHERE owner=? AND task_id=? AND source_hash=?',(owner,record['id'],source_hash)).fetchone()
            if existing:return self.metadata(existing)
            size,count=db.execute('SELECT COALESCE(SUM(size_bytes),0),COUNT(*) FROM artifacts').fetchone()
            if size+len(raw)>100_000_000 or count>=100:raise ArtifactError('storage_full')
            db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(identifier,record['id'],owner,kind,filename,mime,len(raw),hashlib.sha256(raw).hexdigest(),source_hash,now,now+TTL,raw))
            db.execute('INSERT OR REPLACE INTO artifact_deliveries VALUES(?,?,?,NULL)',(record['id'],owner,kind))
            row=db.execute('SELECT * FROM artifacts WHERE id=?',(identifier,)).fetchone()
        return self.metadata(row)

    def download(self,scope,task_id,identifier):
        self.cleanup()
        with self.connect() as db:row=db.execute('SELECT * FROM artifacts WHERE owner=? AND task_id=? AND id=?',(self.owner(scope),task_id,identifier)).fetchone()
        if not row:raise ArtifactError('not_found')
        raw=bytes(row['data'])
        if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ArtifactError('render_failed')
        return self.metadata(row),raw
