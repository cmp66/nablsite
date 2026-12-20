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
