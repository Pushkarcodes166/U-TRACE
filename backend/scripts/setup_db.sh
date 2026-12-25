#!/usr/bin/env bash
# U-TRACE :: start PostgreSQL/PostGIS and apply migrations.
#
# Works with either a system PostgreSQL or the conda-forge build used by this
# project (set PGBIN to override). Safe to re-run: migrations are idempotent.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$(dirname "$HERE")"
PGBIN="${PGBIN:-$(dirname "$(command -v pg_ctl 2>/dev/null || echo /usr/lib/postgresql/16/bin/pg_ctl)")}"
PGDATA="${PGDATA:-/tmp/utrace_pg}"
PGSOCK="${PGSOCK:-/tmp/utrace_pgsock}"
DB_NAME="${DB_NAME:-bmc_encroachment}"
DB_USER="${DB_USER:-postgres}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"

echo "== U-TRACE database setup =="
echo "PGBIN  : $PGBIN"
echo "PGDATA : $PGDATA"

if [ ! -d "$PGDATA" ]; then
  echo "-- initialising a new cluster at $PGDATA"
  mkdir -p "$PGDATA" "$PGSOCK"
  "$PGBIN/initdb" -D "$PGDATA" -U "$DB_USER" --auth=trust -E UTF8 >/dev/null
fi

if ! "$PGBIN/pg_ctl" -D "$PGDATA" status >/dev/null 2>&1; then
  echo "-- starting PostgreSQL"
  mkdir -p "$PGSOCK"
  "$PGBIN/pg_ctl" -D "$PGDATA" \
    -o "-c listen_addresses=127.0.0.1 -c port=$DB_PORT -c unix_socket_directories=$PGSOCK -c shared_buffers=256MB" \
    -l /tmp/utrace_pg.log start >/dev/null
  sleep 2
else
  echo "-- PostgreSQL already running"
fi

PSQL="$PGBIN/psql -h $DB_HOST -p $DB_PORT -U $DB_USER -v ON_ERROR_STOP=1"

if ! $PSQL -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1; then
  echo "-- creating database $DB_NAME"
  $PSQL -c "CREATE DATABASE $DB_NAME"
fi

echo "-- enabling PostGIS"
$PSQL -d "$DB_NAME" -q -c "CREATE EXTENSION IF NOT EXISTS postgis" >/dev/null

echo "-- applying migrations"
for f in "$BACKEND"/migrations/*.sql; do
  echo "   $(basename "$f")"
  $PSQL -d "$DB_NAME" -q -f "$f" 2>/dev/null | grep -v '^$' || true
done

COUNT=$($PSQL -d "$DB_NAME" -tAc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='property_monitor'")
echo "-- property_monitor tables: $COUNT"
echo "== database ready =="
