# Weave

Weave is an intelligent multi-agent orchestration prototype for legal and regulatory compliance workflows. It classifies natural-language tasks using the five-dimensional TRIBE taxonomy, selects supported capabilities through a separate router, and coordinates specialised agents to produce evidence-linked, reviewable outputs.

## Architecture

```text
Browser → Next.js → FastAPI
                      ├─ TRIBE classifier
                      ├─ Capability Router v0.4
                      └─ Document → Research → Drafting (selected capabilities only)
                           ├─ Controlled local document storage
                           ├─ DeepSeek API
                           └─ Brave Search API
                      SQLite: task history, sessions and artifact metadata
```

The application includes document management and preview, task submission, classification and routing explanations, execution records, document and public-source evidence, report generation, human review, file export, task history and operational analytics. It is a research prototype, not a substitute for professional legal review. It does not carry out autonomous external business actions.

## Local installation

The supported installation target is Linux, including Ubuntu under WSL 2 on Windows. Native Windows is not supported by this release because the application relies on POSIX file permissions, no-follow file operations, directory descriptors and file locking. Store the clone in the Linux filesystem (for example `~/projects/weave-fyp`), not `/mnt/c`.

Requirements:
- Python 3.12 for the hash-pinned Linux dependency set.
- Linux Node.js 22.22 or newer in the Node 22 series, or Node 24+, with npm and Git. Verified with Python 3.12.3, Node.js 22.22.2 and npm 10.9.7.
- Internet access for dependencies and live provider requests.
- Your own DeepSeek API key and, for live research, your own Brave Search API key. Provider usage may incur charges. No credentials are distributed with this project.

### Windows: WSL 2

In an administrator PowerShell window, if WSL is not installed:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart if prompted, open Ubuntu and create its local user. Run the remaining commands inside Ubuntu, not PowerShell. Check your WSL version with `wsl -l -v` from Windows. Use WSL version 2.

### Linux / WSL prerequisites

On Ubuntu:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip ca-certificates fonts-dejavu-core
python3 --version
node --version
npm --version
```

Install an appropriate Node.js release for Linux if the existing Node version is absent or too old. See https://nodejs.org/en/download for installation options. Do not use the Windows Node installation from inside WSL.

Authenticate to GitHub in Ubuntu with an account that has access to this repository. For example, use GitHub CLI with `gh auth login --hostname github.com --git-protocol https --web` and `gh auth setup-git`. Clone with the GitHub **Code → HTTPS** URL and enter the cloned directory. Run the following from its root.

```bash
bash scripts/setup_local.sh
.venv/bin/python scripts/local_weave.py configure
```

The configuration prompt accepts credentials without echoing them and creates a local application password (minimum 16 characters). Generate API keys through https://platform.deepseek.com/ and https://api-dashboard.search.brave.com/. The private configuration is written to `~/.config/weave-fyp-local/config.env` with owner-only permissions; the supplied `.env.example` is documentation, not a file to populate and commit. The setup does not copy credentials, sessions or data from another installation.

### Start the application

Terminal 1, from the clone root:

```bash
.venv/bin/python scripts/local_weave.py backend
```

Terminal 2, from the same clone root:

```bash
.venv/bin/python scripts/local_weave.py frontend
```

Open **http://localhost:3000** in your browser and sign in with the password you chose. Leave both terminals running. The backend is on port 8002; its root is not an application page. Stop either service with Ctrl+C. Neither service needs a public tunnel or access to another machine.

To check process liveness, use a third terminal:

```bash
.venv/bin/python scripts/local_weave.py check
```

A healthy response does not confirm provider readiness. Live requests require working API credentials and internet access. Local data is stored outside the repository at `~/.local/share/weave-fyp-local/`. Use a fresh Linux user or isolated test environment for independent clean-install verification. Do not overwrite an existing user's configuration or database.

## Try a workflow

1. Sign in and submit: `Draft a short internal update explaining that the compliance checklist is ready for review, using only the information in this request.`
2. Upload a small non-sensitive synthetic document, preview it, and submit a task requesting analysis of that attached document.
3. With Brave Search configured, ask for official public information on a narrow regulatory topic, then inspect retrieved sources.
4. For the full demonstration, select non-sensitive relevant regulatory documents and ask:

   > My manager wants a short report about how we should handle scheduled waste and customer data. Can you check these four documents, look for any newer official rules, then put together something practical with the main risks, what we should check first, and anything that still needs confirming?

5. Choose PDF, inspect the classification, route, execution statuses, evidence, review issues and report. Generate and open the file. Check Task History and Intelligence Overview.

Live model responses and retrieval results can vary. A successful agent invocation does not establish complete task fulfilment or factual/legal correctness. Verify all regulatory findings against the cited primary sources.

## Research evaluation

TRIBE covers Trigger, Recurrence, Information Dependency, Beneficiary and Execution Complexity. The original dataset comprised 194 tasks (154 development and 40 historical evaluation tasks). The expanded development dataset contains 264 tasks (154 + 110 additional source-grounded examples). Final classification and routing benchmarks were kept separate from development.

| Final classification benchmark (40 tasks) | Mean dimension macro-F1 |
| --- | ---: |
| Multinomial Naive Bayes | 0.259 |
| Logistic Regression | 0.429 |
| Linear SVM | 0.382 |
| DeepSeek | 0.788 |

DeepSeek's exact five-dimension agreement was 13/40 (32.5%). On a separate frozen 40-task routing benchmark, v0.2.1 achieved 6/40, v0.3 10/40, and v0.4 31/40 (77.5%), with v0.4 micro-F1 of 0.919. On the supplementary 45-task professional-domain set, v0.4 achieved 18/45 (40.0%) exact-route agreement and micro-F1 of 0.845. These distinct benchmarks must not be pooled. References were not independently expert-validated. The professional-domain result highlights remaining capability omissions and limited generalisation.

The supplementary Trigger reliability assessment found 32/45 independent agreements (71.1%) and Cohen's Kappa of 0.474. This is an annotation reliability estimate on a different task collection, not proof of an improvement caused by a revised rubric.

The [saved research evidence](docs/research/README.md) documents the files, aggregate results, provenance and access routes. The included notebooks preserve their original code cells and saved output. Execution of those notebooks requires the restricted research inputs.

## Verify the installation

Run these checks after setup from the clone root. The frontend HTTP tests start loopback services and use a deterministic workflow fixture. The test suite does not use live provider credits.

```bash
(cd backend && ../.venv/bin/python -m pytest -m 'not protected_benchmark' -q)
(cd frontend && npm run lint && npm run typecheck && npm test)
```

## Troubleshooting

- `Not Found` at port 8002: open the frontend on port 3000 instead.
- Health check succeeds but execution fails: inspect the stage diagnostics. Verify provider credentials and network access; an HTTP 200 alone does not establish valid JSON or successful workflow fulfilment.
- Port occupied: identify the existing process and stop only your own confirmed application instance. Do not kill unrelated processes.
- Login or storage issues: use the Linux filesystem, ensure configuration and storage are owner-only, and do not disable the security controls.
- If configuration changes, restart the backend to load the new settings. Never paste credentials into issues or share the private config file.

## Responsible use

Use synthetic or otherwise authorised material during testing. Live tasks can transmit relevant input and evidence to the configured external providers. Review their terms and data-handling policies. The app is local-only by default, not an enterprise production deployment. Public repository access is not access to a running hosted application. Redistribution of third-party datasets and libraries remains subject to their own terms; repository publication does not override those terms.
