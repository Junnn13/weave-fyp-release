"""Single-user password verification and durable, revocable opaque sessions."""
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

COOKIE = 'weave_session'
SESSION_SECONDS = 12 * 60 * 60
TOKEN = re.compile(r'^[a-f0-9]{64}$')


def password_hash(password: str) -> str:
    if len(password) < 16 or len(password.encode()) > 1024:
        raise ValueError('Use a password of 16 to 1024 bytes')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=131072, r=8, p=1, maxmem=256*1024*1024)
    return f'scrypt${salt.hex()}${digest.hex()}'


class AuthStore:
    def __init__(self, path: str, encoded: str):
        if not re.fullmatch(r'scrypt\$[a-f0-9]{32}\$[a-f0-9]{128}', encoded):
            raise ValueError('WEAVE_PASSWORD_HASH must contain a valid scrypt hash')
        self.encoded = encoded
        self.version = hashlib.sha256(encoded.encode()).hexdigest()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(target, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        os.close(fd)
        self.connection = sqlite3.connect(target, check_same_thread=False)
        self.lock = threading.Lock()
        self.connection.executescript('''
            CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, expires_at REAL, version TEXT);
            CREATE TABLE IF NOT EXISTS attempts (timestamp REAL);
        ''')
        self.connection.commit()

    @staticmethod
    def digest(token): return hashlib.sha256(token.encode()).hexdigest()

    def valid(self, token):
        if not TOKEN.fullmatch(token): return False
        with self.lock:
            row = self.connection.execute('SELECT expires_at, version FROM sessions WHERE digest=?', (self.digest(token),)).fetchone()
            return bool(row and row[0] > time.time() and hmac.compare_digest(row[1], self.version))

    def login(self, password, previous=''):
        # A single-user, global bucket deliberately ignores spoofable IP headers.
        # Hold the lock through verification to bound concurrent memory-hard hashes.
        with self.lock:
            now = time.time()
            self.connection.execute('DELETE FROM attempts WHERE timestamp <= ?', (now - 900,))
            attempts = self.connection.execute('SELECT COUNT(*), MIN(timestamp) FROM attempts').fetchone()
            if attempts[0] >= 5:
                self.connection.commit()
                return None, max(1, int(attempts[1] + 900 - now) + 1)
            self.connection.execute('INSERT INTO attempts VALUES (?)', (now,))
            self.connection.commit()
            _, salt, expected = self.encoded.split('$')
            actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=131072, r=8, p=1, maxmem=256*1024*1024).hex()
            if not hmac.compare_digest(actual, expected): return None, 0
            token = secrets.token_hex(32)
            self.connection.execute('DELETE FROM sessions WHERE expires_at <= ? OR digest = ?', (now, self.digest(previous)))
            # Single user: cap session inventory without binding ownership to a login.
            self.connection.execute('DELETE FROM sessions WHERE digest IN (SELECT digest FROM sessions ORDER BY expires_at DESC LIMIT -1 OFFSET 19)')
            self.connection.execute('INSERT INTO sessions VALUES (?, ?, ?)', (self.digest(token), now + SESSION_SECONDS, self.version))
            self.connection.execute('DELETE FROM attempts')
            self.connection.commit()
            return token, 0

    def logout(self, token):
        with self.lock:
            self.connection.execute('DELETE FROM sessions WHERE digest=?', (self.digest(token),))
            self.connection.commit()

    def close(self): self.connection.close()
