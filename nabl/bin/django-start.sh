#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

# Allow an existing PostgreSQL service configuration to take precedence.
if [[ -z "${PGSERVICEFILE:-}" && -f ../.pg_service.conf ]]; then
    export PGSERVICEFILE="$(cd .. && pwd)/.pg_service.conf"
fi

exec uv run --locked python -B manage.py runserver "$@"
