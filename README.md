# nablsite
Main site for all things NABL

## Setup

Dependencies and the virtual environment are managed with [uv](https://docs.astral.sh/uv/).

```bash
# one-time: install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# create .venv/ and install the locked dependencies (Python 3.14 is downloaded if needed)
uv sync

# configure secrets
# Generate a local Django secret once (keep an existing .env).
if [ ! -e .env ]; then
    (umask 077; uv run python -c 'from secrets import token_urlsafe; print("SECRET_KEY=" + token_urlsafe(64))' > .env)
fi

# enable the git hooks
uv run pre-commit install
```

The database is configured through the PostgreSQL service `nablprod` and `~/.pgpass`.
Define the service in `~/.pg_service.conf` or in the repository's ignored `.pg_service.conf`.
For an existing SSH tunnel, use the tunnel's local host and port and the matching database
and username from `.pgpass`. Keep the password in `.pgpass`. The startup script uses the
repository-local service file when present, or respects an explicit `PGSERVICEFILE`.
`manage.py check` works without a database connection.

## Running

Run Django commands from the `nabl/` directory (code uses `../files/...` relative paths):

```bash
# From the repository root, after establishing the SSH tunnel:
./nabl/bin/django-start.sh

# Optional: specify a different local HTTP port.
./nabl/bin/django-start.sh 127.0.0.1:8001
```

The script starts with `nabl.settings` (the deployed database service). For a separate
development database, pass `--settings=nabl.settings_dev` and configure `nabldev`.

### Local PostgreSQL development and tests

The local Compose service uses PostgreSQL 16 on loopback port 15433 and a persistent
named volume. It has separate credentials from production. From the repository root,
create the ignored credential files once (preserve them on subsequent runs):

```bash
umask 077
if [ ! -e .env.postgres-dev ]; then
    password=$(uv run python -c 'from secrets import token_urlsafe; print(token_urlsafe(32))')
    printf 'POSTGRES_USER=nabl_dev\nPOSTGRES_DB=nabl_dev\nPOSTGRES_PASSWORD=%s\n' "$password" > .env.postgres-dev
    printf '127.0.0.1:15433:*:nabl_dev:%s\n' "$password" > .pgpass-dev
    unset password
fi
if ! [ -f .pg_service.conf ] || ! grep -qx '\[nabldev\]' .pg_service.conf; then
    printf '\n[nabldev]\nhost=127.0.0.1\nport=15433\ndbname=nabl_dev\nuser=nabl_dev\npassfile=%s/.pgpass-dev\n' "$PWD" >> .pg_service.conf
fi
docker compose -p nablsite-dev -f compose.dev.yaml up -d --wait
export PGSERVICEFILE="$PWD/.pg_service.conf"
psql 'service=nabldev' -c 'SELECT current_database(), current_user;'
./nabl/bin/django-start.sh --settings=nabl.settings_dev
```

Stop and restart the service with `docker compose -p nablsite-dev -f compose.dev.yaml stop`
and `docker compose -p nablsite-dev -f compose.dev.yaml up -d --wait`. These commands
preserve the database volume.

Import an authorized custom-format historical snapshot into an empty development database:

```bash
pg_restore --exit-on-error --single-transaction --no-owner --no-privileges \
    --dbname='service=nabldev' /path/to/authorized.dump
```

Keep snapshots in an ignored, private local directory. For a refresh, restore into a
separate empty database first and verify it before replacing an existing working copy.

From `nabl/`, with `PGSERVICEFILE` exported as above:

```bash
uv run python manage.py check --settings=nabl.settings_dev
uv run python manage.py test league --settings=nabl.settings_dev
uv run python manage.py test --settings=nabl.settings_dev
```

Django uses the separate `test_nabl_dev` database for automated tests. A normal test
run creates it from migrations and deletes it afterward. Once the migration baseline
is repaired, use `--keepdb` to reuse it while developing. Currently the initial
migrations fail on a missing legacy `teams` table in a clean database.

Standalone maintenance scripts may default to production settings. Set
`DJANGO_SETTINGS_MODULE=nabl.settings_dev` before using scripts that initialize Django
themselves, and review their database targets before running write operations. The Java
webapp's JDBC configuration would also need to point to the local database; that setup
has yet to be validated.

## Dependencies

```bash
uv add <package>                      # add a runtime dependency
uv add --dev <package>                # add a dev tool (black, flake8, ...)
uv lock --upgrade                     # refresh all pins
uv lock --upgrade-package django      # refresh one package
uv sync --locked                      # CI / deploy: fail if uv.lock is stale
```

`pyproject.toml` declares the dependencies and `uv.lock` pins them; commit both.
`exclude-newer = "7 days"` is set in `pyproject.toml`, so releases newer than a week are not
picked up. To take a brand-new release of one package (for example a security fix), exempt it in
`[tool.uv]`, then run `uv lock --upgrade-package <name>`:

```toml
exclude-newer-package = { django = false }
```

Do not use the one-off `--exclude-newer <date>` flag for this: it rewrites the lockfile's
cutoff, after which `uv lock --check` / `uv sync --locked` (and the pre-commit hook) fail.
