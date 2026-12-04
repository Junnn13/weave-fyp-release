#!/usr/bin/env python3
"""Local-only launcher for Linux and WSL 2. Services bind to the local loopback interface."""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = Path.home() / '.config' / 'weave-fyp-local'
DATA_DIR = Path.home() / '.local' / 'share' / 'weave-fyp-local'
CONFIG = CONFIG_DIR / 'config.env'
DEFAULTS = {
    'DEEPSEEK_BASE_URL': 'https://api.deepseek.com',
    'DEEPSEEK_MODEL': 'deepseek-flash',
    'DEEPSEEK_TIMEOUT_SECONDS': '60',
    'DEEPSEEK_MAX_TOKENS': '512',
    'DEEPSEEK_REASONING_EFFORT': 'none',
}
KEYS = set(DEFAULTS) | {'DEEPSEEK_API_KEY', 'BRAVE_API_KEY', 'WEAVE_PASSWORD_HASH'}


def private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(f'Expected an owner-only directory: {path}')


def base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items()
            if not k.startswith(('DEEPSEEK_', 'BRAVE_', 'WEAVE_', 'TUNNEL_', 'CF_', 'NEXT_PUBLIC_'))}


def configure() -> None:
    private_dir(CONFIG_DIR)
    if CONFIG.exists() or CONFIG.is_symlink():
        raise RuntimeError(f'Configuration already exists at {CONFIG}. Edit it locally rather than overwriting it.')
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.authentication import password_hash
    deepseek = getpass.getpass('DeepSeek API key: ').strip()
    brave = getpass.getpass('Brave Search API key (optional for non-research tasks): ').strip()
    if not deepseek:
        raise RuntimeError('A DeepSeek API key is required.')
    password = getpass.getpass('Choose a local application password (at least 16 characters): ')
    if password != getpass.getpass('Confirm password: '):
        raise RuntimeError('Passwords do not match.')
    values = {**DEFAULTS, 'DEEPSEEK_API_KEY': deepseek, 'BRAVE_API_KEY': brave,
              'WEAVE_PASSWORD_HASH': password_hash(password)}
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        for key, value in values.items():
            out.write(f'{key}={shlex.quote(value)}\n')
    print(f'Created private configuration: {CONFIG}. No credentials were printed.')


def load_config() -> dict[str, str]:
    private_dir(CONFIG_DIR)
    if not CONFIG.exists():
        raise RuntimeError('Run configure first.')
    fd = os.open(CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding='utf-8') as inp:
        info = os.fstat(inp.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError('Configuration must be an owner-only regular file.')
        values = dict(DEFAULTS)
        seen = set()
        for line in inp:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            name, sep, raw = line.partition('=')
            if not sep or name not in KEYS or name in seen:
                raise RuntimeError('Invalid or duplicate configuration entry.')
            seen.add(name)
            parts = shlex.split(raw, comments=True)
            if len(parts) != 1:
                raise RuntimeError(f'Invalid value for {name}.')
            values[name] = parts[0]
    if not values.get('DEEPSEEK_API_KEY'):
        raise RuntimeError('DeepSeek API key is missing.')
    if not re.fullmatch(r'scrypt\$[a-f0-9]{32}\$[a-f0-9]{128}', values.get('WEAVE_PASSWORD_HASH', '')):
        raise RuntimeError('Missing or invalid application password hash.')
    return values


def start_backend() -> int:
    values = load_config()
    for path in (DATA_DIR, DATA_DIR / 'documents', DATA_DIR / 'data'):
        private_dir(path)
    env = {**base_env(), **values,
           'PYTHONPATH': str(ROOT / 'backend'), 'PYTHONDONTWRITEBYTECODE': '1',
           'WEAVE_DOCUMENT_ROOT': str(DATA_DIR / 'documents'),
           'WEAVE_TASK_DB': str(DATA_DIR / 'data' / 'tasks.sqlite3'),
           'WEAVE_AUTH_DB': str(DATA_DIR / 'data' / 'auth.sqlite3')}
    return subprocess.call([sys.executable, '-m', 'uvicorn', 'app.api.application:app',
                            '--host', '127.0.0.1', '--port', '8002'], cwd=ROOT / 'backend', env=env)


def start_frontend() -> int:
    if not (ROOT / 'frontend' / '.next' / 'BUILD_ID').is_file():
        raise RuntimeError('Frontend build missing. Run scripts/setup_local.sh first.')
    env = {**base_env(), 'WEAVE_BACKEND_URL': 'http://127.0.0.1:8002', 'NEXT_TELEMETRY_DISABLED': '1'}
    return subprocess.call(['npm', 'run', 'start', '--', '--hostname', '127.0.0.1', '--port', '3000'],
                           cwd=ROOT / 'frontend', env=env)


def check() -> int:
    ok = True
    for url in ('http://127.0.0.1:8002/health', 'http://127.0.0.1:3000/api/weave/health'):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as response:
                print(f'{url}: HTTP {response.status} {response.read(256).decode()}')
        except OSError as exc:
            print(f'{url}: unavailable ({type(exc).__name__})')
            ok = False
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['configure', 'backend', 'frontend', 'check'])
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.error('Use Linux or Ubuntu under WSL 2 (not native Windows Python).')
    os.umask(0o077)
    try:
        if args.command == 'configure':
            configure()
            return 0
        return {'backend': start_backend, 'frontend': start_frontend, 'check': check}[args.command]()
    except (OSError, RuntimeError, ValueError) as exc:
        # Never print raw config values or provider response bodies.
        print(f'Local setup error: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
