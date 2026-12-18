#!/bin/sh
# Prepare a mounted SQLite directory, verify it is writable by the app user,
# then drop privileges before starting the trading service.
set -eu

APP_USER="app"
APP_GROUP="app"
DATABASE_PATH="${TRADING_DATABASE_PATH:-/app/data/trading.sqlite3}"
DATABASE_DIR="$(dirname "$DATABASE_PATH")"

if [ "$(id -u)" -eq 0 ]; then
    mkdir -p "$DATABASE_DIR"

    if ! chown "$APP_USER:$APP_GROUP" "$DATABASE_DIR"; then
        echo "ERROR: cannot set ownership on SQLite directory: $DATABASE_DIR" >&2
        echo "Configure the persistent volume so the container can change its owner, or set its owner to UID/GID 10001." >&2
        exit 1
    fi

    # Preserve access to an existing database and SQLite WAL sidecar files
    # without recursively changing ownership of the entire persistent volume.
    for path in "$DATABASE_PATH" "$DATABASE_PATH-wal" "$DATABASE_PATH-shm"; do
        if [ -e "$path" ] && ! chown "$APP_USER:$APP_GROUP" "$path"; then
            echo "ERROR: cannot set ownership on SQLite file: $path" >&2
            exit 1
        fi
    done

    # Fail with a useful storage error before Python emits SQLite's generic
    # "unable to open database file" exception.
    if ! gosu "$APP_USER" sh -c '
        probe="$(mktemp "$1/.sqlite-write-check.XXXXXX")"
        rm -f "$probe"
    ' sh "$DATABASE_DIR"; then
        echo "ERROR: UID 10001 cannot write to SQLite directory: $DATABASE_DIR" >&2
        echo "Check that the Runflare persistent volume is mounted read/write and supports the required ownership/permissions." >&2
        exit 1
    fi

    exec gosu "$APP_USER" "$@"
fi

# Also support platforms that explicitly force a non-root container user.
if [ ! -d "$DATABASE_DIR" ] || [ ! -w "$DATABASE_DIR" ]; then
    echo "ERROR: current container user cannot write to SQLite directory: $DATABASE_DIR" >&2
    echo "Configure the persistent volume for UID/GID 10001 or allow the container entrypoint to initialize its ownership." >&2
    exit 1
fi

exec "$@"
