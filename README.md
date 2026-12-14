# Weave

**Project title:** Development of a Multi-Agent Orchestration System Using Intelligent Task Classification for Legal Compliance SME Workflows

Weave is a Computer Science Final Year Project at Asia Pacific University of Technology & Innovation (APU). The prototype examines how a multi-agent system can classify tasks, select capabilities and produce evidence-linked outputs for human review in legal and regulatory compliance workflows.

[Run Weave](#local-installation) · [Research evaluation](#research-evaluation) · [Datasets and notebooks](docs/research/README.md) · [APU assessment notice](APU-ASSESSMENT.md)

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

The application supports document upload and preview, live research, drafting, human review, and PDF and DOCX export. Task History provides access to saved results and workflow details. Intelligence Overview presents classification, routing, execution and fulfilment analytics.

## Local installation

Use Linux or Ubuntu 24.04 under WSL 2. The application relies on POSIX file permissions, no-follow file operations, directory descriptors and file locking. Keep the clone in the Ubuntu filesystem, for example `~/projects/weave-fyp-release`.

### Requirements

- Python 3.12 for the hash-pinned Linux dependency set.
- Linux Node.js 22.22 or newer in the Node 22 series, or Node 24+, with npm and Git. Verified with Python 3.12.3, Node.js 22.22.2 and npm 10.9.7.
- Internet access for dependencies and live provider requests.
- Your own DeepSeek API key and, for live research, your own Brave Search API key. Provider usage may incur charges. No credentials are distributed with this project.

### Set up Windows Subsystem for Linux 2 (WSL 2)

In an administrator PowerShell window, if WSL is not installed:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart if prompted, open Ubuntu and create its local user. In Windows PowerShell, run `wsl -l -v` and confirm that Ubuntu shows version 2. If it shows version 1, run `wsl --set-version Ubuntu-24.04 2`, using the exact distribution name shown in the list. Run the installation and service commands below in Ubuntu.

### Linux and WSL 2 prerequisites

On Ubuntu:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip ca-certificates fonts-dejavu-core
python3 --version
node --version
npm --version
```

If you need Node.js, install a supported Linux version inside Ubuntu. [Node.js downloads](https://nodejs.org/en/download)

Clone the repository and run setup from its root.

```bash
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/Junnn13/weave-fyp-release.git
cd weave-fyp-release
bash scripts/setup_local.sh
.venv/bin/python scripts/local_weave.py configure
```

### Local API and sign-in configuration

Enter your provider keys at the masked prompt and choose a local application password of at least 16 characters. Live research requires a Brave Search key in addition to the DeepSeek key. [DeepSeek](https://platform.deepseek.com/) · [Brave Search](https://api-dashboard.search.brave.com/)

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

The health check confirms that both local services respond. Live requests also require valid API credentials and internet access. Uploaded documents and SQLite databases are stored outside the repository at `~/.local/share/weave-fyp-local/` and persist across restarts.

### Optional Windows launcher

After setup and configuration, create a local Windows file named `Start Weave.cmd` outside the clone. Replace the distribution and clone path with the values from `wsl -l -v` in PowerShell and `pwd` in Ubuntu.

```bat
@echo off
setlocal
set "DISTRO=Ubuntu-24.04"
set "CLONE=REPLACE_WITH_UBUNTU_CLONE_PATH"

start "Weave backend" wsl.exe -d "%DISTRO%" --cd "%CLONE%" -- bash -lic ".venv/bin/python scripts/local_weave.py backend"
start "Weave frontend" wsl.exe -d "%DISTRO%" --cd "%CLONE%" -- bash -lic ".venv/bin/python scripts/local_weave.py frontend"

powershell.exe -NoProfile -Command "$url='http://127.0.0.1:3000'; $deadline=(Get-Date).AddSeconds(60); while ((Get-Date) -lt $deadline) { try { if ((Invoke-WebRequest -UseBasicParsing -Uri ($url + '/api/weave/health') -TimeoutSec 2).StatusCode -eq 200) { Start-Process ($url + '/'); exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"
if errorlevel 1 (
    echo Weave did not become ready. Check both service windows.
    pause
)
```

Double-click the file when Weave is stopped. It opens the browser after the frontend can reach the backend health endpoint. Leave both service windows running and stop each service with Ctrl+C. Keep Windows security settings in place. If your Windows policy blocks the launcher, use the two Ubuntu terminals above.

## Example workflows

1. Sign in and submit the example request below.

   > Draft a short internal update explaining that the compliance checklist is ready for review, using only the information in this request.
2. Upload a small non-sensitive synthetic document, preview it, and submit a task requesting analysis of that attached document.
3. With Brave Search configured, ask for official public information on a narrow regulatory topic, then inspect retrieved sources.
4. For the full demonstration, select non-sensitive relevant regulatory documents and ask:

   > My manager wants a short report about how we should handle scheduled waste and customer data. Can you check these four documents, look for any newer official rules, then put together something practical with the main risks, what we should check first, and anything that still needs confirming?

5. Choose PDF, inspect the classification, route, execution statuses, evidence, review issues and report. Generate and open the file. Check Task History and Intelligence Overview.

## Research evaluation

TRIBE covers Trigger, Recurrence, Information Dependency, Beneficiary and Execution Complexity. The original dataset comprised 194 tasks (154 development and 40 historical evaluation tasks). The expanded development dataset contains 264 tasks (154 + 110 additional source-grounded examples). Final classification and routing benchmarks were kept separate from development.

| Final classification benchmark (40 tasks) | Mean dimension macro-F1 |
| --- | ---: |
| Multinomial Naive Bayes | 0.259 |
| Logistic Regression | 0.429 |
| Linear support vector machine (SVM) | 0.382 |
| DeepSeek | 0.788 |

DeepSeek's exact five-dimension agreement was 13/40 (32.5%). On a separate frozen 40-task routing benchmark, v0.2.1 achieved 6/40, v0.3 10/40, and v0.4 31/40 (77.5%), with v0.4 micro-F1 of 0.919. On the supplementary 45-task professional-domain set, v0.4 achieved 18/45 (40.0%) exact-route agreement and micro-F1 of 0.845. These distinct benchmarks must not be pooled. References were not independently expert-validated. The professional-domain result highlights remaining capability omissions and limited generalisation.

The supplementary Trigger reliability assessment found 32/45 independent agreements (71.1%) and Cohen's kappa of 0.474. This estimate applies to the original paired ratings on a separate task collection.

The research guide explains which notebook sections can be rerun from the public files and how authorised APU academic assessors may request the complete evidence. It also lists the released datasets and their sources. [Research guide](docs/research/README.md)

## Verify the installation

After setup, check the installed Python dependencies and validate the frontend from the clone root.

```bash
.venv/bin/python -m pip check
(cd frontend && npm run lint && npm run typecheck)
```

Start both services as described above, then run `.venv/bin/python scripts/local_weave.py check` to verify that the frontend can reach the local backend. These checks make no live provider requests.

## Troubleshooting

- If `http://localhost:3000/` fails in the Windows browser, open **http://127.0.0.1:3000/** and sign in there. Use the same address throughout the session. A `Not Found` response at port 8002 means you reached the backend root. Open port 3000 for the UI.
- Run `wsl` commands in Windows PowerShell. Run `sudo apt`, `bash scripts/setup_local.sh` and `.venv/bin/python` inside Ubuntu. If you are in PowerShell, run `wsl -d Ubuntu-24.04` to enter Ubuntu, then `cd ~/projects/weave-fyp-release`.
- For an occupied port, run `ss -ltnp '( sport = :3000 or sport = :8002 )'` in Ubuntu. To check Windows listeners, run `Get-NetTCPConnection -State Listen -LocalPort 3000,8002` in PowerShell. If an earlier Weave instance owns the port, stop it with Ctrl+C in its service terminal. If another app owns the port, arrange to free the port before using the documented launcher.
- If the health check passes but a workflow fails, inspect the stage diagnostics and check the provider key and internet access. Restart the backend after correcting a key. Keep the private configuration file and credentials out of support requests.

## Limitations

AI reasoning can be incomplete, source retrieval can miss relevant material, and generated drafts can contain factual or legal errors. Live model responses and retrieval results can vary. Verify regulatory findings against the cited primary sources and obtain qualified legal review before relying on the output.

Weave is designed for local research use and supports analysis and drafting for human review. Live tasks can transmit relevant input and evidence to the configured external providers. Use synthetic or otherwise authorised material and review the providers' terms and data-handling policies.

## Licensing

The Weave source is available for academic assessment. Third-party dependencies and research data retain their own licences and attribution requirements. [APU assessment notice](APU-ASSESSMENT.md) · [Source attribution and terms](docs/research/DATA-SOURCES.md)
