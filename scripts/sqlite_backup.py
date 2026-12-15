#!/usr/bin/env python3
"""Create, verify and restore consistent SQLite backups for the demo engine.

Stop the trading service before restoring a database. Backups use SQLite's
online backup API, so copying a live WAL database as a plain file is avoided.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


def timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def integrity_check(connection: sqlite3.Connection) -> None:
    result = connection.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {result!r}")


def verify_backup(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"SQLite backup does not exist: {path}")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        integrity_check(connection)
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        required = {"account_snapshots", "trade_events", "account_credentials"}
        missing = sorted(required - tables)
        if missing:
            raise RuntimeError(f"Backup is missing required tables: {', '.join(missing)}")
    finally:
        connection.close()


def backup_database(source: Path, destination: Path) -> Path:
    source = source.expanduser().resolve()
    destination = destination.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Trading database does not exist: {source}")
    if source == destination:
        raise ValueError("Backup destination must differ from the live database")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing backup: {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    if temporary.exists():
        temporary.unlink()

    source_connection = sqlite3.connect(source, timeout=30)
    target_connection = sqlite3.connect(temporary, timeout=30)
    try:
        source_connection.backup(target_connection, pages=256, sleep=0.1)
        integrity_check(target_connection)
        target_connection.close()
        target_connection = None
        os.replace(temporary, destination)
        verify_backup(destination)
        return destination
    finally:
        source_connection.close()
        if target_connection is not None:
            target_connection.close()
        if temporary.exists():
            temporary.unlink()


def restore_database(backup: Path, destination: Path, *, force: bool = False) -> Path:
    backup = backup.expanduser().resolve()
    destination = destination.expanduser().resolve()
    verify_backup(backup)
    if backup == destination:
        raise ValueError("Backup and restore destination must differ")
    if destination.exists() and not force:
        raise FileExistsError(
            f"Database already exists: {destination}; pass --force to preserve it and restore"
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    safety_copy = None
    if destination.is_file():
        safety_copy = destination.with_name(
            f"{destination.stem}.pre-restore-{timestamp()}{destination.suffix or '.sqlite3'}"
        )
        backup_database(destination, safety_copy)

    source_connection = sqlite3.connect(backup, timeout=30)
    target_connection = sqlite3.connect(destination, timeout=30)
    try:
        source_connection.backup(target_connection, pages=256, sleep=0.1)
        integrity_check(target_connection)
    finally:
        target_connection.close()
        source_connection.close()

    verify_backup(destination)
    if safety_copy:
        print(f"Previous database preserved at: {safety_copy}")
    return destination


def default_database() -> Path:
    return Path(os.environ.get("TRADING_DATABASE_PATH", "data/trading.sqlite3"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup_parser = subparsers.add_parser("backup", help="create a consistent SQLite backup")
    backup_parser.add_argument("--database", type=Path, default=default_database())
    backup_parser.add_argument("--output", type=Path)

    verify_parser = subparsers.add_parser("verify", help="check a backup's integrity and schema")
    verify_parser.add_argument("--backup", type=Path, required=True)

    restore_parser = subparsers.add_parser("restore", help="restore a verified backup")
    restore_parser.add_argument("--backup", type=Path, required=True)
    restore_parser.add_argument("--database", type=Path, default=default_database())
    restore_parser.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            output = args.output or Path("backups") / f"trading-{timestamp()}.sqlite3"
            result = backup_database(args.database, output)
            print(f"Backup created and verified: {result}")
        elif args.command == "verify":
            verify_backup(args.backup)
            print(f"Backup integrity and required tables verified: {args.backup}")
        else:
            result = restore_database(args.backup, args.database, force=args.force)
            print(f"Database restored and verified: {result}")
        return 0
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"SQLite backup operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
