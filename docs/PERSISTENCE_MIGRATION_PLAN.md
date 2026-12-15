# SQLite Persistence Migration Plan

**Status:** Design only — no production code or database changes authorized by this document.  
**Baseline:** `main` at `377640e03f8fbdbfbd1ece4f5677c2e928e0d9a0`.  
**Scope:** Reduce per-event persistence cost while preserving every account, balance, open position, pending order, closed deal, event, credential, and idempotency guarantee.

## 1. Executive decision

The first safe optimization is to stop embedding unbounded closed-trade history and the complete idempotency map in every account snapshot.

The current `dump_engine()` serializes account state, positions, pending orders, closed `history`, quotes, and `idempotency`. `SQLiteStateStore.commit()` then JSON-encodes the complete snapshot and upserts it into `account_snapshots` for each emitted event, in the same SQLite transaction as an append to `trade_events`. The store uses one SQLite connection protected by one process-wide `RLock`.

The recommended target is:

- `account_snapshots`: bounded, current recoverable account state only.
- `account_deals`: normalized append-only closed-deal records, one row per `ClosedTrade` (including each partial close).
- `account_idempotency`: durable request-key/result records, with explicit retention semantics and no silent expiry.
- `trade_events`: retain the existing append-only event stream and sequence semantics in this migration. Do not prune it as part of the first optimization.
- Keep the snapshot, event, deal, and idempotency writes atomic in one transaction.

Do **not** shard SQLite, add multiple writer connections, enable multi-worker processing, or change durability pragmas in this migration. Those are separate decisions requiring their own concurrency and crash-recovery evidence.

## 2. Verified current behavior and constraints

### 2.1 Snapshot and event writes

- `dump_engine()` currently includes the complete `engine._history` and `engine._idempotency` collections.
- `TradingEngine._emit()` appends an in-memory `TradeEvent`, serializes the full engine snapshot, and calls `store.commit()`.
- `commit()` performs `BEGIN IMMEDIATE`, checks the account's current maximum event sequence against `expected_sequence`, upserts `account_snapshots`, inserts exactly the next `trade_events` row, then commits.
- `save_snapshot()` also serializes and upserts the complete snapshot, without adding an event. It is used for state that changes outside an emitted event and for idempotency persistence paths.
- `trade_events` is append-only in normal operation and is loaded in full by `load_events()`; WebSocket replay uses bounded `load_events_after()`.
- `account_snapshots` has one row per account. Its row count is bounded by account count, but its payload grows with history and idempotency data.
- The SQLite connection is shared and guarded by one `RLock`; writes from all accounts in this process serialize.

### 2.2 Deal semantics

A `ClosedTrade` contains:

- `position_id`, `symbol`, `side`, `volume`
- `entry_price`, `exit_price`
- `realized_profit`, `commission`
- `reason`, `closed_at`, `deal_id`

A partial close appends a separate `ClosedTrade` and therefore must create a separate deal row. The same position may consequently have multiple deals. `deal_id`, not `position_id`, is the unique identity of a deal.

The current close event payload contains the deal ID and financial/close fields, but does not carry every field required to reconstruct a complete deal (notably side and entry price). Backfill must therefore use the existing snapshot history. New close events should be extended to include all deal fields, or the persistence adapter should receive a typed deal record directly.

### 2.3 Idempotency semantics

The engine accepts caller-provided idempotency keys on order placement and close operations. A repeated key returns the previously stored result. Values may represent an open position, pending order, or closed trade.

There is currently no expiry timestamp, request fingerprint, or documented retry horizon. Therefore **do not introduce TTL deletion in the initial migration**. A TTL is an API behavior change: after expiry, an old retry could execute again. First define the public retry guarantee, then implement expiry/tombstone behavior as a separate, explicitly versioned change.

### 2.4 Existing recovery behavior

On startup, the engine restores its current state from `account_snapshots` and restores its in-memory event sequence from `trade_events`. Registry recovery compares the durable event high-water mark with the restored event sequence and blocks recovery if the sequence is incomplete or inconsistent.

This migration must preserve:
- contiguous per-account event sequence numbers;
- the existing snapshot/event atomic commit boundary;
- recovery blocking on detected corruption;
- the existing full event history and replay cursor behavior.

## 3. Target schema

The following is a logical schema proposal. Final SQL must follow the project's supported SQLite version and migration conventions.

### 3.1 Closed deals

```sql
CREATE TABLE IF NOT EXISTS account_deals (
    account_id TEXT NOT NULL,
    deal_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    volume TEXT NOT NULL,
    entry_price TEXT NOT NULL,
    exit_price TEXT NOT NULL,
    realized_profit TEXT NOT NULL,
    commission TEXT NOT NULL,
    reason TEXT NOT NULL,
    closed_at TEXT NOT NULL,
    source_event_sequence INTEGER,
    created_at TEXT NOT NULL DEFAULT
        (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (account_id, deal_id),
    FOREIGN KEY (account_id)
        REFERENCES account_snapshots(account_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_account_deals_account_closed
    ON account_deals(account_id, closed_at DESC, deal_id DESC);

CREATE INDEX IF NOT EXISTS ix_account_deals_position
    ON account_deals(account_id, position_id, closed_at, deal_id);
```

Store financial decimals as canonical decimal strings, matching current persistence conventions. Do not use SQLite REAL for money, volume, or prices. The composite primary key prevents duplicate insertion during retries and migration reruns.

If the application needs stable chronological pagination, add an integer per-account deal sequence allocated transactionally. Do not rely solely on timestamp ordering because timestamps can collide and clock precision is not a unique ordering key.

### 3.2 Idempotency records

```sql
CREATE TABLE IF NOT EXISTS account_idempotency (
    account_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    result_kind TEXT NOT NULL
        CHECK (result_kind IN ('position', 'order', 'trade')),
    result_id TEXT NOT NULL,
    result_payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    request_fingerprint TEXT,
    PRIMARY KEY (account_id, idempotency_key),
    FOREIGN KEY (account_id)
        REFERENCES account_snapshots(account_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_account_idempotency_expiry
    ON account_idempotency(expires_at)
    WHERE expires_at IS NOT NULL;
```

For the first migration, write `expires_at = NULL` and preserve all existing keys. `result_payload` must preserve the current result representation sufficiently to return the same result shape. A request fingerprint is recommended for future protection against accidental reuse of one key for a different request, but must be introduced with defined API behavior and tests.

### 3.3 Snapshot format version

Add a top-level `snapshot_schema_version` integer to new snapshots. The loader must continue accepting the current legacy format as version 1. The first compact format should contain only:

- account identity, balance, initial balance, currency, version, created time, settings;
- open positions and their remaining commission/stops;
- pending orders;
- latest quotes (subject to the existing quote freshness policy);
- margin-call and deleted flags;
- event sequence/high-water mark if the implementation explicitly adopts it.

It must not contain closed-deal history or the complete idempotency map after cutover.

## 4. Migration phases

### Phase 0 — Freeze baseline and protect data

1. Record the exact deployed application commit and SQLite schema version.
2. Stop account mutation for the duration of the one-time backup/migration, or use a SQLite-consistent backup mechanism while writes continue. A raw copy of a live WAL database is not an acceptable backup procedure.
3. Create a verified backup using SQLite's backup API or a quiesced copy that includes the WAL state.
4. Record per-account counts and checksums:
   - account snapshots and versions;
   - event count, minimum/maximum sequence, and sequence gaps;
   - closed history count and financial sums by account/currency;
   - idempotency key count and result-kind counts;
   - open position and pending-order counts.
5. Keep the backup immutable and verify it can be opened and read.

**Gate:** No migration proceeds until backup restore is demonstrated against a disposable copy.

### Phase 1 — Additive schema only

1. Create `account_deals` and `account_idempotency`.
2. Add migration metadata/version tracking using the repository's existing migration convention (do not invent a parallel migration runner).
3. Do not change reads, snapshot serialization, or engine behavior.
4. Test migration against:
   - a new empty database;
   - a current database;
   - a database with legacy account rows and large history;
   - repeated migration invocation.

**Gate:** Existing accounts still load and trade exactly as before.

### Phase 2 — Backfill from legacy snapshots

For each account:

1. Read the current snapshot and validate its shape.
2. For every legacy `history` entry, insert one `account_deals` row using its original `deal_id`. Preserve all Decimal values as strings and timestamps exactly.
3. For every legacy idempotency entry, insert the corresponding key, result kind, result identity, and serialized result.
4. Use `INSERT ... ON CONFLICT(account_id, deal_id) DO NOTHING` only after verifying that a conflict has identical canonical content. A conflicting payload with the same deal ID is a migration error, not a row to overwrite.
5. Verify, per account:
   - legacy history count equals deal row count;
   - unique deal IDs equal row count;
   - aggregate volume, realized profit, and commission match exactly as Decimal values;
   - idempotency key counts and result kinds match;
   - all original account balances, positions, pending orders, and settings remain unchanged.
6. Mark the account's backfill complete only after all checks pass.

Backfill is restartable and idempotent. It must never delete or rewrite legacy snapshot history during this phase.

**Gate:** All accounts pass exact reconciliation. Any mismatch blocks cutover and leaves the legacy path authoritative.

### Phase 3 — Atomic dual-write

1. Extend the persistence commit contract so the same transaction can write:
   - compact/current snapshot;
   - the next `trade_events` row;
   - zero or more new closed-deal rows;
   - zero or more idempotency records or result updates.
2. On a close, persist the deal using its `deal_id` in the same transaction as the corresponding close event and snapshot.
3. Include complete deal data in the close event or pass a typed deal object to the persistence layer. Do not reconstruct side/entry price from incomplete event payloads.
4. Preserve the existing event sequence check and `BEGIN IMMEDIATE` transaction boundary.
5. Keep reads on the legacy snapshot during the dual-write observation period.
6. Add reconciliation diagnostics that compare the legacy history with the deal table without changing financial state.

**Important:** Do not implement dual-write as two independent commits. A crash between writes could leave a closed position without a deal row or vice versa.

**Gate:** Run repeated close/partial-close/retry/restart scenarios. Every close must result in exactly one deal row per deal ID.

### Phase 4 — Read cutover to normalized tables

1. Change history/deal API reads to query `account_deals`, with bounded pagination and stable ordering.
2. Change idempotency lookup to query `account_idempotency` by account and key.
3. Keep the legacy snapshot fields populated during a rollback window if required, but stop using them as the authoritative source only after dual-write reconciliation is clean.
4. Introduce a versioned compact snapshot loader. For legacy snapshots, continue reading embedded history/idempotency as fallback.
5. Keep all existing public API response fields and ordering semantics unchanged unless a separately reviewed API change is approved.

**Gate:** Compare old and new API responses for the same account and pagination cursor, including partial closes and old idempotency keys.

### Phase 5 — Compact snapshots

Only after Phase 4 has passed:

1. Stop writing `history` and `idempotency` into new snapshots.
2. Keep a compatibility loader for old snapshots.
3. Do not immediately rewrite all existing snapshots in place. Compact them in bounded batches, each with a transaction and a durable migration marker.
4. Verify recovery after process termination at every batch boundary.
5. Preserve event sequence and full `trade_events` rows.

**Gate:** A restart from compact snapshots must reproduce account balance, settings, positions, pending orders, event high-water mark, idempotency results, and deal history exactly.

### Phase 6 — Idempotency retention policy (separate approval)

Before any expiry:
1. Define the API's maximum retry window and whether a key may ever be reused.
2. Define behavior for an expired key: reject as expired, retain a tombstone, or permit reuse. Silent deletion is not acceptable.
3. Define how clients learn the policy and how long a result remains replayable.
4. Add request-fingerprint mismatch tests.
5. Only then schedule bounded cleanup.

Do not tie idempotency cleanup to deal-history retention. They serve different correctness requirements.

## 5. Transaction and concurrency requirements

- Preserve one atomic transaction for snapshot + event + deal + idempotency writes.
- Preserve per-account event sequence compare-and-swap behavior.
- Keep `account_id` in every new primary key and lookup predicate.
- Use `deal_id` for deal uniqueness; `position_id` is not unique across partial closes.
- Do not share a SQLite connection across multiple processes.
- Do not enable multiple Uvicorn workers or multiple engine replicas as a side effect of this migration.
- Do not change `journal_mode`, `synchronous`, `busy_timeout`, or transaction mode without a separate durability review and crash test.
- The current global store lock is a known throughput ceiling. After payload size is bounded, measure lock wait again. If it remains a bottleneck, evaluate a dedicated writer queue or a carefully designed per-database writer—not multiple unsynchronized SQLite connections.
- The SignalR callback currently performs account fanout synchronously. Do not change its locking/fanout model in the same change set; isolate that as a separate measured optimization.

## 6. Required test plan

### Migration tests
- Empty database migration.
- Current-schema upgrade.
- Legacy snapshots with 0, 1, 50, 1,200, and 10,000 deals.
- Large idempotency maps.
- Migration rerun and interrupted/restarted backfill.
- Duplicate deal ID with identical payload and with conflicting payload.
- Multiple accounts with overlapping deal/position IDs.

### Financial invariants
- Account balance before/after migration is exactly equal.
- Deal count, volume, realized profit, commission, and net profit reconcile exactly using Decimal arithmetic.
- Partial close creates one row per closed slice and leaves the correct remaining position/commission.
- Full close, stop loss, take profit, stop-out, and negative-balance reset remain unchanged.
- Open positions, pending orders, settings, and leverage remain unchanged.
- No floating-point conversion is introduced.

### Idempotency tests
- Retry open order with the same key returns the original result and does not create a second position.
- Retry pending order with the same key returns the original order.
- Retry close with the same key returns the original deal and does not close again.
- Same key across different accounts is isolated.
- Restart preserves all idempotency results.
- Reusing a key with a different request follows the explicitly documented policy.
- No expiry occurs in the initial migration.

### Crash/recovery tests
Inject termination/failure:
- before transaction begin;
- after snapshot upsert but before event insert;
- after event insert but before deal insert;
- after deal insert but before commit;
- immediately after commit;
- during backfill and during compact-snapshot batches.

After restart, each account must be either entirely before or entirely after the transaction—never partially committed. Existing recovery checks for contiguous event sequences must continue to work.

### Performance tests
Repeat the isolated persistence benchmark at 50/200/600/1,200/10,000 deals and large idempotency counts. Record:
- snapshot serialized bytes and serialization p50/p95/p99;
- deal/idempotency serialization time;
- transaction duration;
- SQLite busy/lock wait p50/p95/p99;
- write throughput and WAL growth;
- restart/recovery duration;
- API history page latency.

Then repeat the separate-process load test at 1/5/10/25/50/100 accounts with the same synthetic tick workload. Report tick dispatch success separately from feed receipt and full account processing. A benchmark stub must return a valid empty history tick array so the backfill path is not emitting unrelated errors.

## 7. Rollback strategy

- Keep the original backup and legacy snapshots unchanged until the new read path has passed its observation window.
- During dual-write, retain both legacy and normalized representations.
- Feature-flag the history and idempotency read paths independently.
- If reconciliation fails, switch reads back to the legacy snapshot path; do not delete normalized rows.
- If a new write-path defect is found, stop new writes, restore the previous application version, and recover from the last valid atomic snapshot/event state. Do not attempt ad hoc row deletion.
- Never roll back by deleting accounts, resetting balances, truncating event history, or dropping the new tables.
- Document the exact schema version and app commit used for every migration attempt.

## 8. Explicit non-goals

This plan does not authorize:
- changing trading, margin, commission, PnL, stop-out, or order-matching formulas;
- deleting or pruning historical deals or trade events;
- introducing idempotency TTL;
- changing SQLite durability settings;
- adding multi-process SQLite writers or enabling multiple web workers;
- changing Biquote SignalR feed behavior, backfill, or quote fanout;
- changing API response contracts;
- migrating to PostgreSQL or another database.

## 9. Acceptance criteria

The migration is ready for production only when all are true:

1. Every existing account and credential remains present.
2. All existing deal IDs and idempotency keys are preserved.
3. Exact per-account financial reconciliation passes.
4. Restart/recovery tests pass at every injected crash point.
5. Dual-write and read-path parity show zero mismatches.
6. API response compatibility is preserved.
7. The benchmark demonstrates bounded snapshot size as deal history grows.
8. Lock/commit tail latency is measured after the snapshot is compacted.
9. CI passes on the exact commit proposed for deployment.
10. A tested backup restore and documented rollback procedure exist.

**Recommendation:** implement Phase 1 as a separate, additive change only after this plan is reviewed. Do not combine the schema migration with compact snapshot cutover, TTL, SQLite connection redesign, or feed concurrency changes.
