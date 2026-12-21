"""Email/password authentication with short-lived access and rotating refresh tokens."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


_EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,}$")


class AuthError(ValueError):
    pass


class AuthService:
    ACCESS_SECONDS = 900
    REFRESH_DAYS = 30

    def __init__(self, database_path: str | Path, admin_registration_key: str):
        self.database_path = str(database_path)
        self.admin_registration_key = admin_registration_key
        self.db = sqlite3.connect(self.database_path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS auth_users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user','admin')),
                account_id TEXT UNIQUE,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                disabled INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS auth_sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
                access_hash TEXT NOT NULL UNIQUE,
                refresh_hash TEXT NOT NULL UNIQUE,
                access_expires_at TEXT NOT NULL,
                refresh_expires_at TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE INDEX IF NOT EXISTS ix_auth_sessions_user ON auth_sessions(user_id);
            CREATE INDEX IF NOT EXISTS ix_auth_sessions_refresh ON auth_sessions(refresh_hash);
            CREATE TABLE IF NOT EXISTS auth_rate_limits (
                identifier_hash TEXT NOT NULL,
                attempt_type TEXT NOT NULL,
                window_started_at TEXT NOT NULL,
                attempts INTEGER NOT NULL CHECK(attempts >= 0),
                PRIMARY KEY(identifier_hash, attempt_type)
            );
        """)

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _password_hash(password: str, salt: bytes | None = None) -> str:
        salt = salt or secrets.token_bytes(16)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)
        return "scrypt$" + salt.hex() + "$" + digest.hex()

    @staticmethod
    def _verify_password(password: str, encoded: str) -> bool:
        try:
            scheme, salt_hex, digest_hex = encoded.split("$", 2)
            if scheme != "scrypt":
                return False
            candidate = AuthService._password_hash(password, bytes.fromhex(salt_hex)).split("$", 2)[2]
            return hmac.compare_digest(candidate, digest_hex)
        except (ValueError, TypeError):
            return False

    @staticmethod
    def _validate_identity(email: str, full_name: str, password: str) -> tuple[str, str]:
        email = email.strip().lower()
        full_name = " ".join(full_name.split())
        if not _EMAIL.fullmatch(email):
            raise AuthError("invalid_email")
        if not 2 <= len(full_name) <= 120:
            raise AuthError("invalid_full_name")
        if len(password) < 10 or len(password) > 256:
            raise AuthError("password_must_be_10_to_256_characters")
        return email, full_name

    def _create_user(self, email: str, full_name: str, password: str, role: str, account_id: str | None):
        user_id = secrets.token_urlsafe(18)
        try:
            self.db.execute(
                "INSERT INTO auth_users(id,email,full_name,password_hash,role,account_id) VALUES(?,?,?,?,?,?)",
                (user_id, email, full_name, self._password_hash(password), role, account_id),
            )
        except sqlite3.IntegrityError as exc:
            raise AuthError("email_already_registered") from exc
        return user_id

    def register_user(self, email: str, full_name: str, password: str, account_id: str):
        email, full_name = self._validate_identity(email, full_name, password)
        user_id = self._create_user(email, full_name, password, "user", account_id)
        return self.issue_session(user_id)

    def register_admin(self, email: str, full_name: str, password: str, supplied_admin_key: str):
        if not supplied_admin_key or not hmac.compare_digest(supplied_admin_key, self.admin_registration_key):
            raise AuthError("invalid_admin_registration_key")
        email, full_name = self._validate_identity(email, full_name, password)
        user_id = self._create_user(email, full_name, password, "admin", None)
        return self.issue_session(user_id)

    def login(self, email: str, password: str):
        row = self.db.execute(
            "SELECT id,password_hash,disabled FROM auth_users WHERE email=? COLLATE NOCASE",
            (email.strip(),),
        ).fetchone()
        if row is None or row[2] or not self._verify_password(password, row[1]):
            raise AuthError("invalid_email_or_password")
        return self.issue_session(row[0])

    def _identity(self, user_id: str):
        row = self.db.execute(
            "SELECT id,email,full_name,role,account_id,created_at FROM auth_users WHERE id=? AND disabled=0",
            (user_id,),
        ).fetchone()
        if row is None:
            raise AuthError("unauthorized")
        return {
            "id": row[0], "email": row[1], "fullName": row[2], "role": row[3],
            "accountId": row[4], "createdAt": row[5],
        }

    def update_profile(self, user_id: str, full_name: str):
        """Update the authenticated user's display name without changing credentials."""
        normalized = " ".join(str(full_name).split())
        if not 2 <= len(normalized) <= 120:
            raise AuthError("invalid_full_name")
        cursor = self.db.execute(
            "UPDATE auth_users SET full_name=? WHERE id=? AND role='user' AND disabled=0",
            (normalized, user_id),
        )
        if cursor.rowcount != 1:
            raise AuthError("unauthorized")
        return self._identity(user_id)

    def check_and_increment_rate_limit(
        self, identifier: str, attempt_type: str, max_attempts: int, window_minutes: int,
    ) -> bool:
        """Atomically allow up to max_attempts in a rolling fixed window.

        Only a one-way digest of the supplied identifier is persisted.
        """
        raw_identifier = str(identifier or "").strip().lower()
        kind = str(attempt_type or "").strip().lower()
        if not raw_identifier or not kind or not 1 <= int(max_attempts) <= 100 or not 1 <= int(window_minutes) <= 1440:
            raise AuthError("invalid_rate_limit_parameters")
        digest = hashlib.sha256((kind + ":" + raw_identifier).encode("utf-8")).hexdigest()
        cursor = self.db.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE")
            row = cursor.execute(
                """SELECT attempts,
                          (julianday('now') - julianday(window_started_at)) * 1440.0
                   FROM auth_rate_limits
                   WHERE identifier_hash=? AND attempt_type=?""",
                (digest, kind),
            ).fetchone()
            if row is None or row[1] is None or float(row[1]) >= int(window_minutes):
                cursor.execute(
                    """INSERT INTO auth_rate_limits(identifier_hash,attempt_type,window_started_at,attempts)
                       VALUES(?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),1)
                       ON CONFLICT(identifier_hash,attempt_type) DO UPDATE SET
                         window_started_at=excluded.window_started_at,attempts=1""",
                    (digest, kind),
                )
                allowed = True
            elif int(row[0]) >= int(max_attempts):
                allowed = False
            else:
                cursor.execute(
                    "UPDATE auth_rate_limits SET attempts=attempts+1 WHERE identifier_hash=? AND attempt_type=?",
                    (digest, kind),
                )
                allowed = True
            cursor.execute("COMMIT")
            return allowed
        except Exception:
            cursor.execute("ROLLBACK")
            raise
        finally:
            cursor.close()

    def issue_session(self, user_id: str):
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(48)
        now = self._now()
        access_expiry = now + timedelta(seconds=self.ACCESS_SECONDS)
        refresh_expiry = now + timedelta(days=self.REFRESH_DAYS)
        self.db.execute(
            "INSERT INTO auth_sessions(id,user_id,access_hash,refresh_hash,access_expires_at,refresh_expires_at) VALUES(?,?,?,?,?,?)",
            (secrets.token_urlsafe(18), user_id, self._token_hash(access), self._token_hash(refresh),
             access_expiry.isoformat(), refresh_expiry.isoformat()),
        )
        return {"accessToken": access, "refreshToken": refresh,
                "tokenType": "Bearer", "expiresIn": self.ACCESS_SECONDS,
                "user": self._identity(user_id)}

    def resolve_access(self, access: str):
        if not access:
            return None
        row = self.db.execute(
            """SELECT u.id,u.email,u.full_name,u.role,u.account_id,u.created_at
               FROM auth_sessions s JOIN auth_users u ON u.id=s.user_id
               WHERE s.access_hash=? AND s.revoked=0 AND u.disabled=0
                 AND julianday(s.access_expires_at)>julianday('now')""",
            (self._token_hash(access),),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0], "email": row[1], "fullName": row[2], "role": row[3],
            "accountId": row[4], "createdAt": row[5],
        }

    def refresh(self, refresh_token: str):
        digest = self._token_hash(refresh_token or "")
        row = self.db.execute(
            """SELECT s.id,s.user_id FROM auth_sessions s JOIN auth_users u ON u.id=s.user_id
               WHERE s.refresh_hash=? AND s.revoked=0 AND u.disabled=0
                 AND julianday(s.refresh_expires_at)>julianday('now')""",
            (digest,),
        ).fetchone()
        if row is None:
            raise AuthError("invalid_or_expired_refresh_token")
        cursor = self.db.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE")
            cursor.execute("UPDATE auth_sessions SET revoked=1 WHERE id=? AND revoked=0", (row[0],))
            if cursor.rowcount != 1:
                raise AuthError("invalid_or_expired_refresh_token")
            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise
        finally:
            cursor.close()
        return self.issue_session(row[1])

    def logout(self, refresh_token: str | None):
        if refresh_token:
            self.db.execute("UPDATE auth_sessions SET revoked=1 WHERE refresh_hash=?",
                            (self._token_hash(refresh_token),))

    def disable_account(self, account_id: str):
        self.db.execute(
            "UPDATE auth_users SET disabled=1 WHERE account_id=?",
            (account_id,),
        )
        self.db.execute(
            "UPDATE auth_sessions SET revoked=1 WHERE user_id IN "
            "(SELECT id FROM auth_users WHERE account_id=?)",
            (account_id,),
        )

    def has_admins(self) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM auth_users WHERE role='admin' LIMIT 1"
        ).fetchone()
        return row is not None

    def close(self):
        self.db.close()
