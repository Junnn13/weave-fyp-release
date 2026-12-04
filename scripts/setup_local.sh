#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(uname -s) != Linux ]]; then echo 'Use Linux or Ubuntu under WSL 2.' >&2; exit 1; fi
python3 -c 'import sys; sys.exit("Use Python 3.12 for the release lockfile") if sys.version_info[:2] != (3, 12) else None'
command -v node >/dev/null
command -v npm >/dev/null
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); if ((major !== 22 || minor < 22) && major < 24) { console.error("Use Node.js 22.22 or later in the 22 series, or Node.js 24 or newer."); process.exit(1) }'
# Do not pass any existing provider credentials to the dependency installer or build.
while IFS= read -r key; do
    case "$key" in DEEPSEEK_*|BRAVE_*|WEAVE_*|TUNNEL_*|CF_*|NEXT_PUBLIC_*) unset "$key";; esac
done < <(compgen -e)
export NEXT_TELEMETRY_DISABLED=1
umask 077
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r backend/requirements-linux-py312.lock
.venv/bin/python -m pip install --no-build-isolation --no-deps -e './backend[dev]'
.venv/bin/python -m pip check
(cd frontend && npm ci --legacy-peer-deps && npm run build)
printf '\nSetup complete. Run .venv/bin/python scripts/local_weave.py configure\n'
