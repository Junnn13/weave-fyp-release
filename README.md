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

Use Linux or Ubuntu 24.04 under WSL 2. The application relies on POSIX file permissions, no-follow file operations, directory descriptors and file locking. Keep the clone in the Ubuntu filesystem, for example `~/projects/weave-fyp-release`.

Requirements:
- Python 3.12 for the hash-pinned Linux dependency set.
- Linux Node.js 22.22 or newer in the Node 22 series, or Node 24+, with npm and Git. Verified with Python 3.12.3, Node.js 22.22.2 and npm 10.9.7.
- Internet access for dependencies and live provider requests.
- Your own DeepSeek API key and, for live research, your own Brave Search API key. Provider usage may incur charges. No credentials are distributed with this project.

### Set up WSL 2 on Windows

In an administrator PowerShell window, if WSL is not installed:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart if prompted, open Ubuntu and create its local user. In Windows PowerShell, run `wsl -l -v` and confirm that Ubuntu shows version 2. If it shows version 1, run `wsl --set-version Ubuntu-24.04 2`, using the exact distribution name shown in the list. Run the installation and service commands below in Ubuntu.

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

Clone the repository and run setup from its root.

```bash
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/Junnn13/weave-fyp-release.git
cd weave-fyp-release
bash scripts/setup_local.sh
.venv/bin/python scripts/local_weave.py configure
```

### Protect and correct local configuration

The configuration prompt hides what you type. Use your own [DeepSeek API key](https://platform.deepseek.com/) and, for live research, a [Brave Search API key](https://api-dashboard.search.brave.com/). Choose a local application password of at least 16 characters.

The launcher stores the API keys and a scrypt hash of the application password in `~/.config/weave-fyp-local/config.env`. It creates the directory with mode `700` and the file with mode `600`, checks ownership and rejects symlinks. The keys are readable by your Ubuntu user. Keep them out of the clone, including `.env.example`, which is a configuration reference.

To correct a key, stop the backend and open the existing file in a local Ubuntu editor.

```bash
nano ~/.config/weave-fyp-local/config.env
```

Replace the value on the existing `DEEPSEEK_API_KEY=` or `BRAVE_API_KEY=` line. Keep one assignment per key, keep `WEAVE_PASSWORD_HASH` intact and use `BRAVE_API_KEY=''` if you are leaving Brave Search unconfigured. Save the file and restart the backend. If the editor changed the permissions, run the following as the Ubuntu user who owns the configuration.

```bash
chmod 700 ~/.config/weave-fyp-local
chmod 600 ~/.config/weave-fyp-local/config.env
```

The `configure` command refuses to overwrite an existing configuration.

### Start the application

Terminal 1, from the clone root:

```bash
.venv/bin/python scripts/local_weave.py backend
```

Terminal 2, from the same clone root:

```bash
.venv/bin/python scripts/local_weave.py frontend
```

Open **http://127.0.0.1:3000/** in your browser and sign in with the password you chose. Leave both terminals running. The frontend uses port 3000 and the backend uses port 8002. Both bind to the Linux loopback interface. Stop each service with Ctrl+C in its terminal.

To check process liveness, use a third terminal:

```bash
.venv/bin/python scripts/local_weave.py check
```

A healthy response confirms that the services respond. Live requests also require working API credentials and internet access. Uploaded documents and SQLite databases are stored outside the repository at `~/.local/share/weave-fyp-local/` and persist across restarts.

### Optional one-click startup on Windows

This example follows the Dell test workflow of starting both WSL services and opening the Windows browser. Complete setup and configuration first. Create a local file named `Start Weave.cmd` in Windows, outside the clone. Replace the distribution and clone path with the values from `wsl -l -v` in PowerShell and `pwd` in Ubuntu.

```bat
@echo off
setlocal
set "DISTRO=Ubuntu-24.04"
set "CLONE=/home/YOUR_UBUNTU_USER/projects/weave-fyp-release"

start "Weave backend" wsl.exe -d "%DISTRO%" --cd "%CLONE%" -- bash -lic ".venv/bin/python scripts/local_weave.py backend"
start "Weave frontend" wsl.exe -d "%DISTRO%" --cd "%CLONE%" -- bash -lic ".venv/bin/python scripts/local_weave.py frontend"

powershell.exe -NoProfile -Command "$url='http://127.0.0.1:3000'; $deadline=(Get-Date).AddSeconds(60); while ((Get-Date) -lt $deadline) { try { if ((Invoke-WebRequest -UseBasicParsing -Uri ($url + '/api/weave/health') -TimeoutSec 2).StatusCode -eq 200) { Start-Process ($url + '/'); exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"
if errorlevel 1 (
    echo Weave did not become ready. Check both service windows.
    pause
)
```

Double-click the file when Weave is stopped. It opens the browser after the frontend can reach the backend health endpoint. Leave both service windows running and stop each service with Ctrl+C. Keep Windows security settings in place. If your Windows policy blocks the launcher, use the two Ubuntu terminals above.

## Dell laptop deployment acceptance

The project owner verified the release candidate from a clean GitHub clone on a Dell laptop running Ubuntu 24.04 under WSL 2. The checks covered README installation, all eight capability routing combinations, unsupported-action handling, document uploads, live research, drafting, PDF and DOCX exports, Task History, Intelligence Overview, workflow traceability, restart and database persistence, and one-click startup with automatic browser opening.

The final Document → Research → Drafting workflow processed four documents and retrieved six online sources. One Drafting structured-output validation failure succeeded on retry. This was functional acceptance testing. AI reasoning, coverage of relevant sources and factual accuracy remain limited and require human review.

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

- If `http://localhost:3000/` fails in the Windows browser, open **http://127.0.0.1:3000/** and sign in there. Use the same address throughout the session. A `Not Found` response at port 8002 means you reached the backend root. Open port 3000 for the UI.
- Run `wsl` commands in Windows PowerShell. Run `sudo apt`, `bash scripts/setup_local.sh` and `.venv/bin/python` inside Ubuntu. If you are in PowerShell, run `wsl -d Ubuntu-24.04` to enter Ubuntu, then `cd ~/projects/weave-fyp-release`.
- For an occupied port, run `ss -ltnp '( sport = :3000 or sport = :8002 )'` in Ubuntu. To check Windows listeners, run `Get-NetTCPConnection -State Listen -LocalPort 3000,8002` in PowerShell. If an earlier Weave instance owns the port, stop it with Ctrl+C in its service terminal. If another app owns the port, arrange to free the port before using the documented launcher.
- If the health check passes but a workflow fails, inspect the stage diagnostics and check the provider key and internet access. Restart the backend after correcting a key. Keep the private configuration file and credentials out of support requests.

## Responsible use

Use synthetic or otherwise authorised material during testing. Live tasks can transmit relevant input and evidence to the configured external providers. Review their terms and data-handling policies. The app is local-only by default, not an enterprise production deployment. Public repository access is not access to a running hosted application. Redistribution of third-party datasets and libraries remains subject to their own terms; repository publication does not override those terms.

## Licensing

The project source is shared for assessment. The owner has granted no general code license. Third-party dependencies and research sources retain their own terms. See the [research source terms and access notes](docs/research/README.md#source-terms-and-access) for the scope of the saved evidence.
