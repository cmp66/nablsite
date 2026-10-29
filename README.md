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
cp .env.example .env     # then set SECRET_KEY

# enable the git hooks
uv run pre-commit install
```

The database is configured through the Postgres service `nablprod` (`pg_service.conf`)
and `~/.pgpass`, which are not part of this repo. `manage.py check` works without a
database; anything that touches the DB needs them.

## Running

Run Django commands from the `nabl/` directory (code uses `../files/...` relative paths):

```bash
cd nabl
uv run python manage.py runserver
```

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
