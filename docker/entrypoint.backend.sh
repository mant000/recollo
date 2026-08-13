#!/bin/sh
set -eu

if [ -z "${RECOLLO_DATABASE_URL:-}" ]; then
  RECOLLO_DATABASE_URL="$(python -c 'import os; from urllib.parse import quote; user=quote(os.environ.get("POSTGRES_USER", "recollo"), safe=""); password=quote(os.environ.get("POSTGRES_PASSWORD", "recollo"), safe=""); database=quote(os.environ.get("POSTGRES_DB", "recollo"), safe=""); print(f"postgresql+psycopg://{user}:{password}@postgres:5432/{database}")')"
  export RECOLLO_DATABASE_URL
fi

alembic upgrade head
exec "$@"
