"""Credenciais locais por clínica para DEMONSTRAÇÃO — não é autenticação de produção.

Guarda SHA-256 de segredos aleatórios de 256 bits, nunca tokens em claro.
Vincula o escopo de clínica e o papel à credencial, não a parâmetros do navegador.
Para produção usar OIDC/OAuth, HTTPS, MFA, rate limiting, gestão de chaves,
logs auditáveis, controles LGPD e revisão de segurança.
"""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
from uuid import uuid4

UTC = timezone.utc
ROLES = frozenset({'viewer', 'operator', 'clinic_admin'})
CLINIC_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{1,63}$')
TOKEN_PATTERN = re.compile(r'^nx_[A-Za-z0-9_-]{43}$')


@dataclass(frozen=True)
class AccessIdentity:
    clinic_id: str
    role: str
    credential_id: str
    expires_at: datetime


@dataclass(frozen=True)
class IssuedCredential:
    credential_id: str
    secret: str  # Mostrar uma única vez; jamais salvar em logs ou no código.
    expires_at: datetime


class AccessStore:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        # Não prometer isolamento de arquivos em sistemas de arquivo sem POSIX.
        if os.name == 'posix':
            os.chmod(self.path, 0o600)
        with self._connect() as con:
            con.executescript('''
              CREATE TABLE IF NOT EXISTS access_credentials (
                credential_id TEXT PRIMARY KEY,
                token_digest TEXT UNIQUE NOT NULL,
                clinic_id TEXT NOT NULL,
                role TEXT NOT NULL,
                issued_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                revoked_at INTEGER
              );
              CREATE INDEX IF NOT EXISTS ix_credential_clinic
                ON access_credentials(clinic_id,expires_at);
            ''')

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=10.0)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout = 10000')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _seconds(now: datetime | None) -> int:
        value = now or datetime.now(UTC)
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('Data precisa conter fuso')
        return int(value.timestamp())

    def issue(self, clinic_id: str, *, role: str = 'viewer', ttl_minutes: int = 60,
              now: datetime | None = None) -> IssuedCredential:
        if not isinstance(clinic_id, str) or not CLINIC_PATTERN.fullmatch(clinic_id):
            raise ValueError('Identificador de clínica inválido')
        if role not in ROLES:
            raise ValueError('Papel não permitido')
        if type(ttl_minutes) is not int or not (1 <= ttl_minutes <= 90 * 24 * 60):
            raise ValueError('Prazo inválido')
        issued = self._seconds(now)
        expiry = issued + 60 * ttl_minutes
        secret = 'nx_' + secrets.token_urlsafe(32)
        assert TOKEN_PATTERN.fullmatch(secret)
        digest = hashlib.sha256(secret.encode('ascii')).hexdigest()
        credential_id = uuid4().hex
        with self._connect() as db:
            with db:
                db.execute('''INSERT INTO access_credentials
                    (credential_id,token_digest,clinic_id,role,issued_at,expires_at)
                    VALUES (?,?,?,?,?,?)''',
                    (credential_id,digest,clinic_id,role,issued,expiry))
        return IssuedCredential(credential_id, secret,
                                datetime.fromtimestamp(expiry,UTC))

    def authenticate(self, token: str | None,
                     *, now: datetime | None = None) -> AccessIdentity | None:
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode('ascii')).hexdigest()
        with self._connect() as db:
            row = db.execute('''SELECT * FROM access_credentials
                   WHERE token_digest = ?''', (digest,)).fetchone()
        if row is None or not hmac.compare_digest(row['token_digest'], digest):
            return None
        if row['revoked_at'] is not None or row['expires_at'] <= self._seconds(now):
            return None
        return AccessIdentity(row['clinic_id'],row['role'],row['credential_id'],
                              datetime.fromtimestamp(row['expires_at'],UTC))

    def revoke(self, credential_id: str, *, now: datetime | None = None) -> bool:
        if not isinstance(credential_id,str) or not re.fullmatch(r'[a-f0-9]{32}',credential_id):
            raise ValueError('ID de credencial inválido')
        with self._connect() as db:
            with db:
                changed = db.execute('''UPDATE access_credentials
                   SET revoked_at = ? WHERE credential_id = ? AND revoked_at IS NULL''',
                   (self._seconds(now), credential_id))
                return changed.rowcount == 1

    def list_credentials(self, clinic_id: str | None = None) -> list[dict]:
        # Nenhum segredo nem hash de token é retornado.
        with self._connect() as db:
            if clinic_id is None:
                rows = db.execute('''SELECT credential_id,clinic_id,role,issued_at,
                             expires_at,revoked_at FROM access_credentials
                             ORDER BY issued_at,credential_id''').fetchall()
            else:
                rows = db.execute('''SELECT credential_id,clinic_id,role,issued_at,
                             expires_at,revoked_at FROM access_credentials
                             WHERE clinic_id = ? ORDER BY issued_at,credential_id''',
                             (clinic_id,)).fetchall()
        return [dict(row) for row in rows]
