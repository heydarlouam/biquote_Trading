"""SQLite snapshot and append-only event persistence for local accounts."""
from __future__ import annotations

import json
import os
import sqlite3
from decimal import Decimal
from pathlib import Path
from threading import RLock
from typing import Mapping


class ConcurrentWriteError(RuntimeError):
    """Raised when a stale engine tries to overwrite a newer account state."""


class SQLiteStateStore:
    """Small SQLite store; each state snapshot and its event commit atomically."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = RLock()
        self._connection = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._connection.execute("PRAGMA busy_timeout=5000")
        self._connection.executescript("""
            CREATE TABLE IF NOT EXISTS market_quotes (
                symbol TEXT PRIMARY KEY,
                bid TEXT NOT NULL,
                ask TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                market_state TEXT NOT NULL,
                stale INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE IF NOT EXISTS account_snapshots (
                account_id TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE IF NOT EXISTS trade_events (
                account_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY (account_id, sequence),
                FOREIGN KEY (account_id) REFERENCES account_snapshots(account_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS account_deals (
                account_id TEXT NOT NULL,
                deal_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                PRIMARY KEY (account_id, deal_id),
                FOREIGN KEY (account_id) REFERENCES account_snapshots(account_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS ix_account_deals_account_created
                ON account_deals(account_id, created_at, deal_id);
            CREATE TABLE IF NOT EXISTS idempotency_results (
                account_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                PRIMARY KEY(account_id, idempotency_key),
                FOREIGN KEY(account_id) REFERENCES account_snapshots(account_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS ix_idempotency_results_account_created ON idempotency_results(account_id, created_at);
            CREATE INDEX IF NOT EXISTS ix_trade_events_account_time
                ON trade_events(account_id, occurred_at DESC);
            CREATE TABLE IF NOT EXISTS account_credentials (
                account_id TEXT PRIMARY KEY,
                key_hash TEXT NOT NULL UNIQUE,
                revoked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                last_used_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                initial_balance TEXT,
                FOREIGN KEY (account_id) REFERENCES account_snapshots(account_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS account_creation_events (
                ip_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE INDEX IF NOT EXISTS ix_account_creation_ip_day
                ON account_creation_events(ip_hash, created_at);
            CREATE TABLE IF NOT EXISTS admin_audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                account_id TEXT,
                source_ip TEXT,
                outcome TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE INDEX IF NOT EXISTS ix_admin_audit_created
                ON admin_audit_events(created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS ix_admin_audit_account
                ON admin_audit_events(account_id, id DESC);
            CREATE TABLE IF NOT EXISTS wallets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 120),
                currency TEXT NOT NULL CHECK(length(trim(currency)) BETWEEN 2 AND 12),
                network TEXT NOT NULL CHECK(length(trim(network)) BETWEEN 1 AND 80),
                wallet_address TEXT NOT NULL CHECK(length(trim(wallet_address)) BETWEEN 1 AND 512),
                image_url TEXT,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                display_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE INDEX IF NOT EXISTS ix_wallets_active_order
                ON wallets(is_active, display_order, created_at);
            CREATE TABLE IF NOT EXISTS transactions (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                user_name TEXT NOT NULL,
                user_email TEXT NOT NULL,
                type TEXT NOT NULL CHECK(type IN ('deposit','withdrawal')),
                status TEXT NOT NULL CHECK(status IN ('pending','processing','completed','rejected')),
                amount TEXT NOT NULL,
                wallet_id TEXT,
                wallet_name TEXT NOT NULL,
                wallet_currency TEXT NOT NULL,
                wallet_network TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                destination_address TEXT,
                tx_hash TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                completed_at TEXT,
                rejected_at TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_transactions_account_created
                ON transactions(account_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS ix_transactions_status_created
                ON transactions(status, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS ix_transactions_type_created
                ON transactions(type, created_at DESC, id DESC);
            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, user_email TEXT NOT NULL,
                subject TEXT NOT NULL CHECK(length(trim(subject)) BETWEEN 1 AND 120),
                category TEXT NOT NULL CHECK(category IN ('general','deposit','withdrawal','verification','security','other')),
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','in_progress','closed')),
                priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('normal','high','urgent')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), closed_at TEXT, closed_by TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_tickets_user_created ON tickets(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS ix_tickets_status_updated ON tickets(status, updated_at DESC);
            CREATE TABLE IF NOT EXISTS ticket_messages (
                id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
                sender_id TEXT NOT NULL, sender_role TEXT NOT NULL CHECK(sender_role IN ('user','admin')),
                message TEXT NOT NULL CHECK(length(trim(message)) BETWEEN 1 AND 10000),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), read_at TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_ticket_messages_ticket_created ON ticket_messages(ticket_id, created_at, id);
        """)
        try:
            self._connection.execute("ALTER TABLE account_credentials ADD COLUMN last_used_at TEXT")
        except sqlite3.OperationalError:
            pass
        self._connection.execute("UPDATE account_credentials SET last_used_at=created_at WHERE last_used_at IS NULL")
        try:
            self._connection.execute("ALTER TABLE account_credentials ADD COLUMN initial_balance TEXT")
        except sqlite3.OperationalError:
            pass
        self._backfill_legacy_deals()
        self._backfill_legacy_idempotency()
        for column, definition in (
            ("lease_owner", "TEXT"),
            ("lease_until", "TEXT"),
        ):
            try:
                self._connection.execute(
                    f"ALTER TABLE account_credentials ADD COLUMN {column} {definition}"
                )
            except sqlite3.OperationalError:
                pass

    @staticmethod
    def _compact_snapshot(snapshot: Mapping[str, object]) -> dict:
        compact = dict(snapshot)
        compact.pop("history", None)
        compact.pop("idempotency", None)
        compact.pop("_idempotency_delta", None)
        return compact

    def _backfill_legacy_deals(self) -> None:
        """Move legacy snapshot history into the append-only deal table, idempotently."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT account_id, payload FROM account_snapshots"
            ).fetchall()
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                for account_id, raw_payload in rows:
                    try:
                        snapshot = json.loads(raw_payload)
                    except (TypeError, ValueError):
                        continue
                    for deal in snapshot.get("history", ()):
                        deal_id = deal.get("deal_id")
                        if not deal_id:
                            continue
                        encoded = json.dumps(deal, separators=(",", ":"), sort_keys=True)
                        existing = cursor.execute(
                            "SELECT payload FROM account_deals WHERE account_id=? AND deal_id=?",
                            (account_id, str(deal_id)),
                        ).fetchone()
                        if existing is not None and existing[0] != encoded:
                            raise RuntimeError(
                                f"conflicting legacy deal payload for account {account_id}, deal {deal_id}"
                            )
                        cursor.execute(
                            "INSERT OR IGNORE INTO account_deals(account_id, deal_id, payload) VALUES(?, ?, ?)",
                            (account_id, str(deal_id), encoded),
                        )
                cursor.execute("COMMIT")
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    def _backfill_legacy_idempotency(self) -> None:
        """Backfill legacy idempotency descriptors into normalized storage."""
        with self._lock:
            rows = self._connection.execute("SELECT account_id, payload FROM account_snapshots").fetchall()
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                for account_id, raw_payload in rows:
                    try:
                        legacy = json.loads(raw_payload).get("idempotency", {})
                    except (TypeError, ValueError):
                        continue
                    for key, result in legacy.items():
                        encoded = json.dumps(result, separators=(",", ":"), sort_keys=True)
                        cursor.execute(
                            "INSERT OR IGNORE INTO idempotency_results(account_id, idempotency_key, payload) VALUES(?, ?, ?)",
                            (account_id, str(key), encoded),
                        )
                cursor.execute("COMMIT")
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    def commit(self, account_id: str, snapshot: Mapping[str, object], event: Mapping[str, object], expected_sequence: int) -> None:
        payload = json.dumps(self._compact_snapshot(snapshot), separators=(",", ":"), sort_keys=True)
        event_payload = json.dumps(event["payload"], separators=(",", ":"), sort_keys=True)
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                current_sequence = cursor.execute(
                    "SELECT COALESCE(MAX(sequence), 0) FROM trade_events WHERE account_id=?",
                    (account_id,),
                ).fetchone()[0]
                if int(current_sequence) != int(expected_sequence):
                    raise ConcurrentWriteError(
                        f"stale account state for {account_id}: expected event sequence "
                        f"{expected_sequence}, found {current_sequence}"
                    )
                event_sequence = int(event["sequence"])
                if event_sequence != int(expected_sequence) + 1:
                    raise ValueError("event sequence must immediately follow expected_sequence")
                cursor.execute("""
                    INSERT INTO account_snapshots(account_id, version, payload)
                    VALUES(?, ?, ?)
                    ON CONFLICT(account_id) DO UPDATE SET
                        version=excluded.version, payload=excluded.payload,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                """, (account_id, int(snapshot["account"]["version"]), payload))
                cursor.execute("""
                    INSERT INTO trade_events(account_id, sequence, event_type, occurred_at, aggregate_id, payload)
                    VALUES(?, ?, ?, ?, ?, ?)
                """, (account_id, int(event["sequence"]), str(event["event_type"]),
                      str(event["occurred_at"]), str(event["aggregate_id"]), event_payload))
                deals_to_store = []
                if str(event["event_type"]) == "position_closed":
                    deal_id = event["payload"].get("deal_id")
                    deal = event["payload"].get("deal")
                    if deal_id and isinstance(deal, Mapping):
                        deals_to_store.append((deal_id, deal))
                elif str(event["event_type"]) == "account_liquidated":
                    for deal in event["payload"].get("closed_deals", ()):
                        if isinstance(deal, Mapping) and deal.get("deal_id"):
                            deals_to_store.append((deal["deal_id"], deal))
                for deal_id, deal in deals_to_store:
                    deal_encoded = json.dumps(deal, separators=(",", ":"), sort_keys=True)
                    cursor.execute(
                        "INSERT INTO account_deals(account_id, deal_id, payload) VALUES(?, ?, ?) "
                        "ON CONFLICT(account_id, deal_id) DO NOTHING",
                        (account_id, str(deal_id), deal_encoded),
                    )
                self._store_idempotency_rows(cursor, account_id, snapshot.get("_idempotency_delta", snapshot.get("idempotency", {})))
                if str(event["event_type"]) == "account_reset":
                    cursor.execute("DELETE FROM account_deals WHERE account_id=?", (account_id,))
                    cursor.execute("DELETE FROM idempotency_results WHERE account_id=?", (account_id,))
                cursor.execute("COMMIT")
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    def save_snapshot(self, account_id: str, snapshot: Mapping[str, object], expected_sequence: int) -> None:
        payload = json.dumps(self._compact_snapshot(snapshot), separators=(",", ":"), sort_keys=True)
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                current_sequence = cursor.execute(
                    "SELECT COALESCE(MAX(sequence), 0) FROM trade_events WHERE account_id=?",
                    (account_id,),
                ).fetchone()[0]
                if int(current_sequence) != int(expected_sequence):
                    raise ConcurrentWriteError(
                        f"stale account snapshot for {account_id}: expected event sequence "
                        f"{expected_sequence}, found {current_sequence}"
                    )
                cursor.execute("""
                    INSERT INTO account_snapshots(account_id, version, payload)
                    VALUES(?, ?, ?)
                    ON CONFLICT(account_id) DO UPDATE SET
                        version=excluded.version, payload=excluded.payload,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                """, (account_id, int(snapshot["account"]["version"]), payload))
                self._store_idempotency_rows(cursor, account_id, snapshot.get("_idempotency_delta", snapshot.get("idempotency", {})))
                cursor.execute("COMMIT")
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    @staticmethod
    def _store_idempotency_rows(cursor, account_id: str, records: Mapping[str, object]) -> None:
        for key, result in records.items():
            encoded = json.dumps(result, separators=(",", ":"), sort_keys=True)
            cursor.execute(
                """INSERT INTO idempotency_results(account_id, idempotency_key, payload)
                   VALUES(?, ?, ?)
                   ON CONFLICT(account_id, idempotency_key) DO NOTHING""",
                (account_id, str(key), encoded),
            )

    def register_account(self, account_id: str, key_hash: str, snapshot: Mapping[str, object], *,
                         ip_hash: str | None = None, daily_limit: int = 20) -> None:
        payload = json.dumps(snapshot, separators=(",", ":"), sort_keys=True)
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                cursor.execute("INSERT INTO account_snapshots(account_id, version, payload) VALUES(?, ?, ?)",
                               (account_id, int(snapshot["account"]["version"]), payload))
                if ip_hash is not None:
                    cursor.execute("DELETE FROM account_creation_events WHERE julianday(created_at) < julianday('now','-30 days')")
                    count = cursor.execute(
                        "SELECT COUNT(*) FROM account_creation_events WHERE ip_hash=? AND date(created_at)=date('now')",
                        (ip_hash,),
                    ).fetchone()[0]
                    if count >= daily_limit:
                        raise ValueError("account_limit: daily account creation limit reached")
                cursor.execute("INSERT INTO account_credentials(account_id, key_hash, initial_balance) VALUES(?, ?, ?)",
                               (account_id, key_hash, str(snapshot["account"]["balance"])))
                if ip_hash is not None:
                    cursor.execute("INSERT INTO account_creation_events(ip_hash) VALUES(?)", (ip_hash,))
                cursor.execute("COMMIT")
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    def account_id_for_key(self, key_hash: str) -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT account_id FROM account_credentials WHERE key_hash=? AND revoked=0", (key_hash,)
            ).fetchone()
            if row:
                self._connection.execute(
                    "UPDATE account_credentials SET last_used_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE account_id=?",
                    (row[0],),
                )
        return row[0] if row else None

    def touch_account(self, account_id: str) -> bool:
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE account_credentials SET last_used_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                "WHERE account_id=? AND revoked=0",
                (account_id,),
            )
            return cursor.rowcount == 1

    def claim_account_lease(self, account_id: str, owner_id: str, ttl_seconds: int = 15) -> bool:
        """Atomically claim or renew one account's market-processing lease."""
        if not owner_id or not 1 <= int(ttl_seconds) <= 300:
            raise ValueError("invalid account lease owner or TTL")
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                cursor.execute("""
                    UPDATE account_credentials
                    SET lease_owner=?,
                        lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now', ?)
                    WHERE account_id=? AND revoked=0 AND (
                        lease_owner IS NULL OR lease_until IS NULL
                        OR julianday(lease_until) <= julianday('now')
                        OR lease_owner=?
                    )
                """, (owner_id, f"+{int(ttl_seconds)} seconds", account_id, owner_id))
                claimed = cursor.rowcount == 1
                cursor.execute("COMMIT")
                return claimed
            except Exception:
                cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    def owns_account_lease(self, account_id: str, owner_id: str) -> bool:
        """Check that this owner still holds an unexpired account lease."""
        with self._lock:
            row = self._connection.execute("""
                SELECT 1 FROM account_credentials
                WHERE account_id=? AND lease_owner=? AND lease_until IS NOT NULL
                  AND julianday(lease_until) > julianday('now') AND revoked=0
            """, (account_id, owner_id)).fetchone()
        return row is not None

    def release_account_leases(self, owner_id: str) -> int:
        """Release every account lease currently owned by this process."""
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE account_credentials SET lease_owner=NULL, lease_until=NULL WHERE lease_owner=?",
                (owner_id,),
            )
            return int(cursor.rowcount)

    def account_lease_owner(self, account_id: str) -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT lease_owner FROM account_credentials WHERE account_id=? AND revoked=0",
                (account_id,),
            ).fetchone()
        return row[0] if row else None

    def replace_account_key(self, account_id: str, key_hash: str) -> None:
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE account_credentials SET key_hash=?, revoked=0, last_used_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE account_id=?",
                (key_hash, account_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(account_id)

    def revoke_account_key(self, account_id: str) -> None:
        with self._lock:
            self._connection.execute(
                "UPDATE account_credentials SET revoked=1 WHERE account_id=?", (account_id,)
            )

    def expired_account_ids(self, inactive_days: int = 30) -> tuple[str, ...]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT account_id FROM account_credentials WHERE revoked=0 AND julianday(last_used_at) < julianday('now', ?)",
                (f"-{inactive_days} days",),
            ).fetchall()
        return tuple(row[0] for row in rows)

    def delete_account(self, account_id: str) -> None:
        with self._lock:
            self._connection.execute("DELETE FROM account_snapshots WHERE account_id=?", (account_id,))

    def list_account_metadata(self) -> tuple[dict, ...]:
        """Return non-secret metadata for every active demo account."""
        with self._lock:
            rows = self._connection.execute("""
                SELECT account_id, created_at, last_used_at
                FROM account_credentials
                WHERE revoked=0
                ORDER BY created_at DESC, account_id
            """).fetchall()
        return tuple({
            "account_id": row[0],
            "created_at": row[1],
            "last_used_at": row[2],
            "credential_status": "active",
        } for row in rows)

    def initial_balance(self, account_id: str) -> str | None:
        """Return the immutable opening balance when captured for this account."""
        with self._lock:
            row = self._connection.execute(
                "SELECT initial_balance FROM account_credentials WHERE account_id=?",
                (account_id,),
            ).fetchone()
        return row[0] if row else None

    def list_account_ids(self) -> tuple[str, ...]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT account_id FROM account_credentials WHERE revoked=0 ORDER BY created_at"
            ).fetchall()
        return tuple(row[0] for row in rows)

    def load_snapshot(self, account_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM account_snapshots WHERE account_id=?", (account_id,)
            ).fetchone()
            if row is None:
                return None
            snapshot = json.loads(row[0])
            deal_rows = self._connection.execute(
                "SELECT payload FROM account_deals WHERE account_id=? ORDER BY created_at, deal_id",
                (account_id,),
            ).fetchall()
            idempotency_rows = self._connection.execute(
                "SELECT idempotency_key, payload FROM idempotency_results WHERE account_id=? ORDER BY created_at, idempotency_key",
                (account_id,),
            ).fetchall()
        # Legacy snapshots may still carry history; merge by deal ID during rollout.
        history_by_id = {
            str(item.get("deal_id")): item
            for item in snapshot.get("history", ())
            if item.get("deal_id")
        }
        for (payload,) in deal_rows:
            deal = json.loads(payload)
            history_by_id[str(deal["deal_id"])] = deal
        snapshot["history"] = list(history_by_id.values())
        idempotency = dict(snapshot.get("idempotency", {}))
        idempotency.update({str(key): json.loads(payload) for key, payload in idempotency_rows})
        snapshot["idempotency"] = idempotency
        return snapshot

    def load_events(self, account_id: str) -> tuple[dict, ...]:
        with self._lock:
            rows = self._connection.execute("""
                SELECT sequence, event_type, occurred_at, aggregate_id, payload
                FROM trade_events WHERE account_id=? ORDER BY sequence
            """, (account_id,)).fetchall()
        return tuple({
            "sequence": row[0], "event_type": row[1], "occurred_at": row[2],
            "aggregate_id": row[3], "payload": json.loads(row[4]),
        } for row in rows)

    def save_quote(self, quote) -> bool:
        """Persist a quote unless the database already holds a newer source timestamp."""
        from datetime import timezone
        timestamp = quote.timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
        with self._lock:
            cursor = self._connection.execute("""
                INSERT INTO market_quotes(symbol, bid, ask, timestamp, market_state, stale)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    bid=excluded.bid, ask=excluded.ask, timestamp=excluded.timestamp,
                    market_state=excluded.market_state, stale=excluded.stale,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                WHERE excluded.timestamp >= market_quotes.timestamp
            """, (
                quote.symbol, str(quote.bid), str(quote.ask), timestamp,
                quote.market_state, int(quote.stale),
            ))
            return cursor.rowcount == 1

    def load_quotes(self) -> tuple[object, ...]:
        """Load the latest shared quote set for this database."""
        from datetime import datetime
        from .domain import Quote
        with self._lock:
            rows = self._connection.execute("""
                SELECT symbol, bid, ask, timestamp, market_state, stale
                FROM market_quotes ORDER BY symbol
            """).fetchall()
        return tuple(
            Quote(
                row[0], Decimal(row[1]), Decimal(row[2]),
                datetime.fromisoformat(row[3]), row[4], bool(row[5]),
            )
            for row in rows
        )

    def latest_event_sequence(self, account_id: str) -> int:
        """Return the durable high-water mark for one account."""
        with self._lock:
            row = self._connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) FROM trade_events WHERE account_id=?",
                (account_id,),
            ).fetchone()
        return int(row[0])

    def load_events_after(self, account_id: str, sequence: int, limit: int = 500) -> tuple[dict, ...]:
        """Read a bounded durable event page after a WebSocket replay cursor."""
        if sequence < 0:
            raise ValueError("sequence cannot be negative")
        if not 1 <= limit <= 5000:
            raise ValueError("limit must be between 1 and 5000")
        with self._lock:
            rows = self._connection.execute("""
                SELECT sequence, event_type, occurred_at, aggregate_id, payload
                FROM trade_events
                WHERE account_id=? AND sequence>?
                ORDER BY sequence
                LIMIT ?
            """, (account_id, int(sequence), int(limit))).fetchall()
        return tuple({
            "sequence": row[0], "event_type": row[1], "occurred_at": row[2],
            "aggregate_id": row[3], "payload": json.loads(row[4]),
        } for row in rows)

    def backup_to(self, destination: str | Path) -> Path:
        """Create an atomic, integrity-checked online backup of the live database."""
        destination = Path(destination).expanduser().resolve()
        source = Path(self.path).expanduser().resolve()
        if destination == source:
            raise ValueError("Backup destination must differ from the live database")
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite existing backup: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        if temporary.exists():
            temporary.unlink()
        target = sqlite3.connect(temporary, timeout=30)
        try:
            with self._lock:
                self._connection.backup(target, pages=256, sleep=0.1)
            integrity = target.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError(f"SQLite backup integrity check failed: {integrity!r}")
            tables = {
                row[0] for row in target.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            required = {"account_snapshots", "trade_events", "account_credentials"}
            missing = sorted(required - tables)
            if missing:
                raise RuntimeError("SQLite backup is missing required tables: " + ", ".join(missing))
            target.close()
            target = None
            os.replace(temporary, destination)
            return destination
        finally:
            if target is not None:
                target.close()
            if temporary.exists():
                temporary.unlink()

    def record_admin_audit(
        self, action: str, *, account_id: str | None = None,
        source_ip: str | None = None, outcome: str = "success",
        details: Mapping[str, object] | None = None,
    ) -> int:
        """Persist an administrator action without storing credentials or secrets."""
        if not action or outcome not in {"success", "denied", "failure"}:
            raise ValueError("invalid admin audit action or outcome")
        encoded = json.dumps(dict(details or {}), separators=(",", ":"), sort_keys=True, default=str)
        with self._lock:
            cursor = self._connection.execute(
                """INSERT INTO admin_audit_events(action, account_id, source_ip, outcome, details)
                   VALUES(?, ?, ?, ?, ?)""",
                (action, account_id, source_ip, outcome, encoded),
            )
            return int(cursor.lastrowid)

    def load_admin_audit(self, limit: int = 100) -> tuple[dict, ...]:
        """Return the newest bounded administrator audit records."""
        if not 1 <= int(limit) <= 1000:
            raise ValueError("audit limit must be between 1 and 1000")
        with self._lock:
            rows = self._connection.execute(
                """SELECT id, action, account_id, source_ip, outcome, details, created_at
                   FROM admin_audit_events ORDER BY id DESC LIMIT ?""",
                (int(limit),),
            ).fetchall()
        return tuple({
            "id": row[0], "action": row[1], "account_id": row[2],
            "source_ip": row[3], "outcome": row[4],
            "details": json.loads(row[5]), "created_at": row[6],
        } for row in rows)


    def list_wallets(self, *, active_only: bool = False) -> tuple[dict, ...]:
        """Return persisted wallet destinations in configured display order."""
        query = (
            "SELECT id, name, currency, network, wallet_address, image_url, "
            "is_active, display_order, created_at, updated_at FROM wallets"
        )
        if active_only:
            query += " WHERE is_active=1"
        query += " ORDER BY display_order ASC, created_at ASC, id ASC"
        with self._lock:
            rows = self._connection.execute(query).fetchall()
        return tuple({
            "id": row[0],
            "name": row[1],
            "currency": row[2],
            "network": row[3],
            "wallet_address": row[4],
            "image_url": row[5],
            "is_active": bool(row[6]),
            "display_order": row[7],
            "created_at": row[8],
            "updated_at": row[9],
        } for row in rows)

    def create_wallet(self, wallet: Mapping[str, object]) -> dict:
        from uuid import uuid4

        wallet_id = str(wallet.get("id") or uuid4())
        values = (
            wallet_id,
            str(wallet["name"]).strip(),
            str(wallet["currency"]).strip().upper(),
            str(wallet["network"]).strip(),
            str(wallet["wallet_address"]).strip(),
            str(wallet["image_url"]).strip() if wallet.get("image_url") else None,
            int(bool(wallet.get("is_active", True))),
            int(wallet.get("display_order", 0)),
        )
        with self._lock:
            self._connection.execute(
                """INSERT INTO wallets(
                       id, name, currency, network, wallet_address, image_url,
                       is_active, display_order
                   ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
        return next(item for item in self.list_wallets() if item["id"] == wallet_id)

    def update_wallet(self, wallet_id: str, wallet: Mapping[str, object]) -> dict | None:
        allowed = {
            "name", "currency", "network", "wallet_address",
            "image_url", "is_active", "display_order",
        }
        if not set(wallet).issubset(allowed):
            raise ValueError("unsupported wallet fields")
        current = next(
            (item for item in self.list_wallets() if item["id"] == wallet_id),
            None,
        )
        if current is None:
            return None
        merged = {**current, **dict(wallet)}
        values = (
            str(merged["name"]).strip(),
            str(merged["currency"]).strip().upper(),
            str(merged["network"]).strip(),
            str(merged["wallet_address"]).strip(),
            str(merged["image_url"]).strip() if merged.get("image_url") else None,
            int(bool(merged["is_active"])),
            int(merged["display_order"]),
            wallet_id,
        )
        with self._lock:
            cursor = self._connection.execute(
                """UPDATE wallets SET
                       name=?, currency=?, network=?, wallet_address=?, image_url=?,
                       is_active=?, display_order=?,
                       updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                   WHERE id=?""",
                values,
            )
            if cursor.rowcount != 1:
                return None
        return next(item for item in self.list_wallets() if item["id"] == wallet_id)

    def delete_wallet(self, wallet_id: str) -> bool:
        with self._lock:
            cursor = self._connection.execute(
                "DELETE FROM wallets WHERE id=?",
                (wallet_id,),
            )
            return cursor.rowcount == 1

    @staticmethod
    def _transaction_out(row) -> dict:
        keys = (
            "id", "account_id", "user_id", "user_name", "user_email", "type",
            "status", "amount", "wallet_id", "wallet_name", "wallet_currency",
            "wallet_network", "wallet_address", "destination_address", "tx_hash",
            "created_at", "updated_at", "completed_at", "rejected_at",
        )
        return dict(zip(keys, row))

    def create_transaction(self, record: Mapping[str, object]) -> dict:
        from uuid import uuid4
        transaction_id = str(record.get("id") or uuid4())
        with self._lock:
            self._connection.execute(
                """INSERT INTO transactions(
                    id, account_id, user_id, user_name, user_email, type, status,
                    amount, wallet_id, wallet_name, wallet_currency, wallet_network,
                    wallet_address, destination_address, tx_hash
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    transaction_id, str(record["account_id"]), str(record["user_id"]),
                    str(record["user_name"]), str(record["user_email"]),
                    str(record["type"]), "pending", str(record["amount"]),
                    record.get("wallet_id"), str(record["wallet_name"]),
                    str(record["wallet_currency"]), str(record["wallet_network"]),
                    str(record["wallet_address"]), record.get("destination_address"),
                    record.get("tx_hash"),
                ),
            )
            row = self._connection.execute(
                "SELECT id, account_id, user_id, user_name, user_email, type, status, amount, "
                "wallet_id, wallet_name, wallet_currency, wallet_network, wallet_address, "
                "destination_address, tx_hash, created_at, updated_at, completed_at, rejected_at "
                "FROM transactions WHERE id=?", (transaction_id,),
            ).fetchone()
        return self._transaction_out(row)

    def list_transactions(self, *, account_id: str | None = None,
                          transaction_type: str | None = None,
                          status: str | None = None, limit: int = 500) -> tuple[dict, ...]:
        clauses, values = [], []
        if account_id is not None:
            clauses.append("account_id=?"); values.append(account_id)
        if transaction_type is not None:
            clauses.append("type=?"); values.append(transaction_type)
        if status is not None:
            clauses.append("status=?"); values.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        query = (
            "SELECT id, account_id, user_id, user_name, user_email, type, status, amount, "
            "wallet_id, wallet_name, wallet_currency, wallet_network, wallet_address, "
            "destination_address, tx_hash, created_at, updated_at, completed_at, rejected_at "
            "FROM transactions" + where + " ORDER BY created_at DESC, id DESC LIMIT ?"
        )
        values.append(int(limit))
        with self._lock:
            rows = self._connection.execute(query, values).fetchall()
        return tuple(self._transaction_out(row) for row in rows)

    def get_transaction(self, transaction_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT id, account_id, user_id, user_name, user_email, type, status, amount, "
                "wallet_id, wallet_name, wallet_currency, wallet_network, wallet_address, "
                "destination_address, tx_hash, created_at, updated_at, completed_at, rejected_at "
                "FROM transactions WHERE id=?", (transaction_id,),
            ).fetchone()
        return self._transaction_out(row) if row is not None else None

    def update_transaction_hash(self, transaction_id: str, account_id: str, tx_hash: str) -> dict | None:
        with self._lock:
            cursor = self._connection.execute(
                """UPDATE transactions SET tx_hash=?,
                   updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                   WHERE id=? AND account_id=? AND type='deposit'
                     AND status='pending'""",
                (tx_hash, transaction_id, account_id),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_transaction(transaction_id)

    def transition_transaction(self, transaction_id: str, status: str) -> dict | None:
        if status not in {"processing", "completed", "rejected"}:
            raise ValueError("invalid transaction status")
        timestamp_update = (
            ", completed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')" if status == "completed"
            else ", rejected_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')" if status == "rejected"
            else ""
        )
        with self._lock:
            cursor = self._connection.execute(
                """UPDATE transactions SET status=?,
                   updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')""" + timestamp_update + """
                   WHERE id=? AND status IN ('pending','processing')""",
                (status, transaction_id),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_transaction(transaction_id)

    def restore_transaction_status(self, transaction_id: str, status: str) -> None:
        with self._lock:
            self._connection.execute(
                """UPDATE transactions SET status=?,
                   updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                   completed_at=NULL, rejected_at=NULL
                   WHERE id=?""",
                (status, transaction_id),
            )

    @staticmethod
    def _ticket_out(row) -> dict:
        keys = ('id','user_id','user_email','subject','category','status','priority','created_at','updated_at','closed_at','closed_by')
        return dict(zip(keys, row))

    @staticmethod
    def _ticket_message_out(row) -> dict:
        keys = ('id','ticket_id','sender_id','sender_role','message','created_at','read_at')
        return dict(zip(keys, row))

    def create_ticket(self, *, user_id: str, user_email: str, subject: str, category: str, message: str) -> dict:
        from uuid import uuid4
        ticket_id, message_id = str(uuid4()), str(uuid4())
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute('BEGIN IMMEDIATE')
                cursor.execute("INSERT INTO tickets(id,user_id,user_email,subject,category,status,priority) VALUES(?,?,?,?,?,'open','normal')", (ticket_id,user_id,user_email,subject.strip(),category))
                cursor.execute("INSERT INTO ticket_messages(id,ticket_id,sender_id,sender_role,message) VALUES(?,?,?,'user',?)", (message_id,ticket_id,user_id,message.strip()))
                cursor.execute('COMMIT')
            except Exception:
                cursor.execute('ROLLBACK'); raise
            finally:
                cursor.close()
        return self.get_ticket(ticket_id)

    def list_tickets(self, *, user_id: str | None = None, status: str | None = None, limit: int = 200) -> tuple[dict, ...]:
        clauses, values = [], []
        if user_id is not None: clauses.append('user_id=?'); values.append(user_id)
        if status is not None: clauses.append('status=?'); values.append(status)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        query = 'SELECT id,user_id,user_email,subject,category,status,priority,created_at,updated_at,closed_at,closed_by FROM tickets' + where + ' ORDER BY updated_at DESC,id DESC LIMIT ?'
        values.append(int(limit))
        with self._lock: rows = self._connection.execute(query, values).fetchall()
        return tuple(self._ticket_out(row) for row in rows)

    def list_ticket_messages_for_user(
        self, user_id: str, *, limit: int = 5000,
    ) -> tuple[dict, ...]:
        """Return recent messages for tickets owned by one customer."""
        if not 1 <= int(limit) <= 10000:
            raise ValueError("ticket message limit must be between 1 and 10000")
        with self._lock:
            rows = self._connection.execute(
                """SELECT m.id,m.ticket_id,m.sender_id,m.sender_role,m.message,m.created_at,m.read_at
                   FROM ticket_messages m
                   JOIN tickets t ON t.id=m.ticket_id
                   WHERE t.user_id=?
                   ORDER BY m.created_at DESC,m.id DESC
                   LIMIT ?""",
                (user_id, int(limit)),
            ).fetchall()
        return tuple(self._ticket_message_out(row) for row in reversed(rows))

    def get_ticket(self, ticket_id: str) -> dict | None:
        with self._lock:
            row = self._connection.execute('SELECT id,user_id,user_email,subject,category,status,priority,created_at,updated_at,closed_at,closed_by FROM tickets WHERE id=?',(ticket_id,)).fetchone()
        return self._ticket_out(row) if row else None

    def list_ticket_messages(self, ticket_id: str, *, mark_user_read_by: str | None = None) -> tuple[dict, ...]:
        with self._lock:
            if mark_user_read_by is not None:
                self._connection.execute("UPDATE ticket_messages SET read_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE ticket_id=? AND sender_role='user' AND read_at IS NULL", (ticket_id,))
            rows = self._connection.execute('SELECT id,ticket_id,sender_id,sender_role,message,created_at,read_at FROM ticket_messages WHERE ticket_id=? ORDER BY created_at,id',(ticket_id,)).fetchall()
        return tuple(self._ticket_message_out(row) for row in rows)

    def mark_ticket_messages_read(self, ticket_id: str, *, sender_role: str) -> int:
        """Mark unread messages from the opposite party as read for this viewer."""
        if sender_role not in {"user", "admin"}:
            raise ValueError("invalid ticket reader role")
        incoming_role = "admin" if sender_role == "user" else "user"
        with self._lock:
            cursor = self._connection.execute(
                """UPDATE ticket_messages
                   SET read_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                   WHERE ticket_id=? AND sender_role=? AND read_at IS NULL""",
                (ticket_id, incoming_role),
            )
            return int(cursor.rowcount)

    def create_ticket_message(self, ticket_id: str, *, sender_id: str, sender_role: str, message: str) -> dict | None:
        from uuid import uuid4
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute('BEGIN IMMEDIATE')
                ticket = cursor.execute('SELECT status FROM tickets WHERE id=?',(ticket_id,)).fetchone()
                if ticket is None or ticket[0] == 'closed': cursor.execute('ROLLBACK'); return None
                message_id = str(uuid4())
                cursor.execute('INSERT INTO ticket_messages(id,ticket_id,sender_id,sender_role,message) VALUES(?,?,?,?,?)',(message_id,ticket_id,sender_id,sender_role,message.strip()))
                cursor.execute("UPDATE tickets SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",(ticket_id,))
                row = cursor.execute('SELECT id,ticket_id,sender_id,sender_role,message,created_at,read_at FROM ticket_messages WHERE id=?',(message_id,)).fetchone()
                cursor.execute('COMMIT'); return self._ticket_message_out(row)
            except Exception:
                cursor.execute('ROLLBACK'); raise
            finally: cursor.close()

    def update_ticket_status(self, ticket_id: str, *, status: str, admin_id: str) -> dict | None:
        if status not in {'in_progress','closed'}: raise ValueError('invalid ticket status')
        with self._lock:
            cursor = self._connection.execute("UPDATE tickets SET status=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),closed_at=CASE WHEN ?='closed' THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE NULL END,closed_by=CASE WHEN ?='closed' THEN ? ELSE NULL END WHERE id=? AND status!='closed'",(status,status,status,admin_id,ticket_id))
            if cursor.rowcount != 1: return None
        return self.get_ticket(ticket_id)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
