"""Local multi-account registry with one-time API keys stored only as hashes."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import logging
from threading import RLock
from dataclasses import dataclass
from decimal import Decimal

from .accounts import AccountSettings, TradingAccount
from .engine import TradingEngine
from .persistence import SQLiteStateStore
from .serialization import dump_engine, restore_engine
from .domain import decimal_value

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CreatedAccount:
    account_id: str
    account_key: str
    name: str | None
    currency: str
    balance: Decimal


class AccountLimitError(ValueError):
    """Raised when a source-defined account creation quota is exceeded."""


class AccountRegistry:
    """Create and resolve independent local demo accounts using one-time API keys."""

    def __init__(self, store: SQLiteStateStore, *, pepper: str, conversion_rates=None,
                 default_balance: Decimal | str = "0", max_balance: Decimal | str = "10000000"):
        if len(pepper) < 32:
            raise ValueError("pepper must contain at least 32 characters")
        self.store = store
        self._pepper = pepper.encode("utf-8")
        self.conversion_rates = conversion_rates if hasattr(conversion_rates, "conversion_rate") else dict(conversion_rates or {})
        self.default_balance = decimal_value(default_balance, field="default_balance")
        self.max_balance = decimal_value(max_balance, field="max_balance")
        if self.default_balance < 0 or self.max_balance < self.default_balance:
            raise ValueError("invalid_request: invalid account balance limits")
        self._engines: dict[str, TradingEngine] = {}
        self._lock = RLock()
        self._last_sweep = 0.0
        self._worker_id = secrets.token_urlsafe(24)
        self.lease_ttl_seconds = 15
        # Renew distributed leases periodically, not once per market tick.
        self.lease_renew_interval_seconds = max(1.0, self.lease_ttl_seconds / 3)
        self._lease_last_renewed: dict[str, float] = {}

    def _key_hash(self, key: str) -> str:
        return hmac.new(self._pepper, key.encode("utf-8"), hashlib.sha256).hexdigest()

    def create_account(self, *, balance: Decimal | str | None = None, leverage: int = 300,
                       stop_out_level: Decimal | str = "0", margin_call_level: Decimal | str = "0",
                       name: str | None = None, currency: str = "USD",
                       client_ip: str | None = None) -> CreatedAccount:
        initial = self.default_balance if balance is None else decimal_value(balance, field="balance")
        if not initial.is_finite() or initial < 0 or initial > self.max_balance:
            raise ValueError(f"invalid_request: balance must be between 0 and {self.max_balance}")
        if currency != "USD":
            raise ValueError("invalid_request: Biquote Demo Trading accounts use USD currency only")
        settings = AccountSettings(leverage, decimal_value(stop_out_level, field="stop_out_level"),
                                   decimal_value(margin_call_level, field="margin_call_level"), name)
        account = TradingAccount(initial, currency=currency, settings=settings)
        engine = TradingEngine(account, conversion_rates=self.conversion_rates, store=self.store)
        raw_key = secrets.token_urlsafe(32)
        ip_hash = hmac.new(self._pepper, ("ip:" + client_ip).encode("utf-8"), hashlib.sha256).hexdigest() if client_ip else None
        try:
            self.store.register_account(account.account_id, self._key_hash(raw_key), dump_engine(engine),
                                        ip_hash=ip_hash, daily_limit=20)
        except ValueError as exc:
            if "account_limit" in str(exc):
                raise AccountLimitError(str(exc)) from exc
            raise
        self._engines[account.account_id] = engine
        # Persist the original funding amount as the first immutable financial event.
        engine._emit("account_created", account.account_id, initial_balance=str(initial), balance=str(initial), currency=currency)
        return CreatedAccount(account.account_id, raw_key, name, currency, initial)

    def touch_account(self, account_id: str) -> None:
        if not self.store.touch_account(account_id):
            raise KeyError(account_id)

    def get_engine(self, account_key: str) -> TradingEngine:
        now = time.monotonic()
        if now - self._last_sweep >= 3600:
            with self._lock:
                if now - self._last_sweep >= 3600:
                    self.sweep_expired_accounts()
                    self._last_sweep = now
        if not account_key:
            raise KeyError("invalid account key")
        account_id = self.store.account_id_for_key(self._key_hash(account_key))
        if account_id is None:
            raise KeyError("invalid account key")
        return self.get_engine_by_id(account_id)

    def _resolve_engine(self, account_id: str) -> TradingEngine:
        with self._lock:
            cached = self._engines.get(account_id)
            if cached is not None:
                if cached._deleted:
                    self.store.revoke_account_key(account_id)
                    raise KeyError("account is deleted")
                # Serialize sequence inspection and restoration with engine mutations.
                with cached._lock:
                    durable_sequence = self.store.latest_event_sequence(account_id)
                    local_sequence = cached._events[-1].sequence if cached._events else 0
                    if durable_sequence != local_sequence or cached._persistence_failed:
                        # SQLite is authoritative. Rebuild only from committed state.
                        snapshot = self.store.load_snapshot(account_id)
                        if snapshot is None or snapshot.get("deleted"):
                            cached._deleted = True
                            self.store.revoke_account_key(account_id)
                            raise KeyError("account is deleted")
                        event_rows = self.store.load_events(account_id)
                        sequences = [int(row["sequence"]) for row in event_rows]
                        if sequences != list(range(1, durable_sequence + 1)):
                            cached._persistence_failed = True
                            raise RuntimeError("durable account event stream is incomplete; account recovery is blocked")
                        restore_engine(cached, snapshot, event_rows)
                        restored_sequence = cached._events[-1].sequence if cached._events else 0
                        if restored_sequence != durable_sequence:
                            cached._persistence_failed = True
                            raise RuntimeError("durable account snapshot and event stream are inconsistent")
                        cached._persistence_failed = False
                return cached
            snapshot = self.store.load_snapshot(account_id)
            if snapshot is None:
                raise KeyError(account_id)
            account = snapshot["account"]
            engine = TradingEngine(
                TradingAccount(Decimal("0"), currency=account["currency"], account_id=account_id),
                conversion_rates=self.conversion_rates, store=self.store,
            )
            if engine._deleted:
                self.store.revoke_account_key(account_id)
                raise KeyError("account is deleted")
            self._engines[account_id] = engine
            return engine

    def get_engine_by_id(self, account_id: str) -> TradingEngine:
        """Resolve an active engine internally without exposing account credentials."""
        if account_id not in self.store.list_account_ids():
            raise KeyError(account_id)
        return self._resolve_engine(account_id)

    def active_engines(self) -> tuple[TradingEngine, ...]:
        """Return every non-revoked account engine, loading accounts created by other requests."""
        now = time.monotonic()
        if now - self._last_sweep >= 3600:
            with self._lock:
                if now - self._last_sweep >= 3600:
                    self.sweep_expired_accounts()
                    self._last_sweep = now
        # Account membership is read once per tick, but lease writes and engine
        # recovery are deliberately removed from the hot path. A lease is claimed
        # on discovery and renewed at one-third of its TTL.
        account_ids = self.store.list_account_ids()
        active_ids = set(account_ids)
        for account_id in tuple(self._lease_last_renewed):
            if account_id not in active_ids:
                self._lease_last_renewed.pop(account_id, None)
                self._engines.pop(account_id, None)

        engines = []
        for account_id in account_ids:
            last_renewed = self._lease_last_renewed.get(account_id)
            should_renew = (
                last_renewed is None
                or now - last_renewed >= self.lease_renew_interval_seconds
            )
            if should_renew:
                try:
                    claimed = self.store.claim_account_lease(
                        account_id, self._worker_id, self.lease_ttl_seconds
                    )
                except Exception:
                    # A failed renewal does not invalidate the lease that was
                    # successfully acquired earlier. Continue only while its
                    # original TTL still has a safety margin; after that, stop
                    # processing until ownership can be re-established.
                    if self.owns_processing_lease(account_id):
                        logger.warning(
                            "Could not renew processing lease for account %s; "
                            "continuing under the previous lease only until its "
                            "safety window expires",
                            account_id,
                            exc_info=True,
                        )
                        try:
                            cached = self._engines.get(account_id)
                            engines.append(
                                cached if cached is not None
                                else self._resolve_engine(account_id)
                            )
                        except KeyError:
                            self._lease_last_renewed.pop(account_id, None)
                            logger.warning(
                                "Account %s disappeared while recovering its existing lease",
                                account_id,
                            )
                        except Exception:
                            logger.exception(
                                "Could not resolve account engine %s while lease renewal was unavailable",
                                account_id,
                            )
                        continue

                    self._lease_last_renewed.pop(account_id, None)
                    logger.exception(
                        "Could not claim/renew processing lease for account %s; "
                        "safety window expired, market processing skipped",
                        account_id,
                    )
                    continue
                if not claimed:
                    self._lease_last_renewed.pop(account_id, None)
                    self._engines.pop(account_id, None)
                    logger.warning(
                        "Processing lease is owned by another worker; skipping account %s",
                        account_id,
                    )
                    continue
                self._lease_last_renewed[account_id] = now

            try:
                cached = self._engines.get(account_id)
                engines.append(cached if cached is not None else self._resolve_engine(account_id))
            except KeyError:
                self._lease_last_renewed.pop(account_id, None)
                logger.warning(
                    "Account %s disappeared while assembling active market engines",
                    account_id,
                )
            except Exception:
                logger.exception(
                    "Could not resolve account engine %s; this account will not "
                    "receive this market tick",
                    account_id,
                )
        logger.debug(
            "Active market engines assembled: available=%d registered=%d",
            len(engines), len(account_ids),
        )
        return tuple(engines)

    def owns_processing_lease(self, account_id: str) -> bool:
        """Return locally cached lease ownership while its TTL safety window remains."""
        renewed_at = self._lease_last_renewed.get(account_id)
        return (
            renewed_at is not None
            and time.monotonic() - renewed_at < self.lease_ttl_seconds - 1
        )

    def release_owned_leases(self) -> int:
        """Release market-processing ownership during graceful shutdown."""
        released = self.store.release_account_leases(self._worker_id)
        self._lease_last_renewed.clear()
        return released

    def delete_account(self, account_key: str) -> None:
        engine = self.get_engine(account_key)
        self.revoke_account(engine.account.account_id)

    def rotate_account_key(self, account_id: str) -> str:
        if account_id not in self.store.list_account_ids():
            raise KeyError(account_id)
        snapshot = self.store.load_snapshot(account_id)
        if snapshot is None or snapshot.get("deleted"):
            raise KeyError(account_id)
        raw_key = secrets.token_urlsafe(32)
        self.store.replace_account_key(account_id, self._key_hash(raw_key))
        return raw_key

    def adjust_balance(self, account_id: str, amount, operation: str):
        """Credit or debit an existing account without clearing positions/history."""
        engine = self.get_engine_by_id(account_id)
        # Enforce the account cap atomically with the balance mutation.
        with engine._lock:
            value = decimal_value(amount, field="amount")
            if operation == "credit" and engine.account.balance + value > self.max_balance:
                raise ValueError(f"invalid_request: balance cannot exceed {self.max_balance}")
            engine.adjust_balance(value, operation)
        return engine

    def reactivate_account(self, account_id: str):
        """Reactivate a liquidated account without resetting any account data."""
        engine = self.get_engine_by_id(account_id)
        engine.reactivate()
        return engine

    def revoke_account(self, account_id: str) -> None:
        if account_id not in self.store.list_account_ids():
            raise KeyError(account_id)
        engine = self._engines.get(account_id)
        if engine is None:
            snapshot = self.store.load_snapshot(account_id)
            if snapshot is None:
                raise KeyError(account_id)
            engine = TradingEngine(
                TradingAccount(Decimal("0"), account_id=account_id),
                conversion_rates=self.conversion_rates, store=self.store,
            )
        if not engine._deleted:
            engine.delete()
        self.store.delete_account(account_id)
        self._engines.pop(account_id, None)
        self._lease_last_renewed.pop(account_id, None)



    def sweep_expired_accounts(self, inactive_days: int = 30) -> tuple[str, ...]:
        expired = self.store.expired_account_ids(inactive_days)
        for account_id in expired:
            engine = self._engines.pop(account_id, None)
            if engine is not None and not engine._deleted:
                engine.delete()
            self.store.delete_account(account_id)
        return expired

    def iter_engines(self) -> tuple[TradingEngine, ...]:
        """Alias for active_engines, used by TradingRuntime feed fanout."""
        return self.active_engines()

    def admin_accounts(self) -> tuple[dict, ...]:
        """Load active accounts and credential metadata for the admin API only."""
        records = []
        for metadata in self.store.list_account_metadata():
            try:
                target_engine = self.get_engine_by_id(metadata["account_id"])
            except KeyError:
                continue
            records.append({**metadata, "engine": target_engine})
        return tuple(records)

    def list_account_ids(self) -> tuple[str, ...]:
        return self.store.list_account_ids()
