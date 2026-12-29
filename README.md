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
run creates it from migrations and deletes it afterward. Use `--keepdb` to reuse it
while developing.

The league, draft and stats apps have squashed initial migrations that build their
managed tables on a clean database. Django recognizes these replacements on a
historical database when all the original migrations are recorded as applied.
Keep the original migrations during the transition. Apply and rehearse migrations
on an isolated restored copy before making production schema changes. The schema reconciliation migrations also adopt the historical assignments, admin
statistics and Rotowire tables, creating them on clean installations. They align
column widths, nullability, defaults, primary keys, unique constraints and foreign
keys with the Django models. Existing player, team, transaction and statistics
identifiers are preserved.

During migration, draft picks and game pitchers with player ID zero are converted
to SQL NULL (the legacy missing-player code). Draft forfeiture remains identified
by ownership by the historical Pass team (team ID 0). An owned pick with no
selected player remains an unselected pick. All other historical records are
retained, including news referencing removed players and unusual reporting seasons.
Run these migrations with legacy writers stopped and keep the verified pre-migration
backup for rollback. The historical news player reference remains unconstrained
pending reconciliation of removed player IDs. Historical query indexes are retained
on restored databases.

Standalone maintenance scripts may default to production settings. Set
`DJANGO_SETTINGS_MODULE=nabl.settings_dev` before using scripts that initialize Django
themselves, and review their database targets before running write operations. The Java
webapp's JDBC configuration would also need to point to the local database; that setup
has yet to be validated.

### Database-generated league identifiers

The independent ID migration gives teams, rosters, transactions, draft picks and
carded players their own PostgreSQL identities. Existing independent legacy
sequences are attached to their columns and advanced where needed. Existing
identifiers, including natural keys, are preserved. Django admin and ordinary
ORM inserts allocate new IDs automatically.

Apply these migrations only after stopping legacy and Django writers, including
imports and background jobs. The legacy Java transaction writer must be retired
or updated to obtain the database-generated transaction ID before creating
roster moves. Retire the legacy database-copy utilities that read or update
`idgen`. The migration removes `idgen` and `idgenerator` and cannot be reversed
through Django. Rehearse against a restored backup first and retain a verified
pre-migration backup for rollback.

Explicit-ID historical imports must preserve the original IDs and advance the
affected generators before writers resume. For example, after importing
transactions, run this in psql against the intended database in the same
transaction as the import (or while all writers remain stopped):

```sql
BEGIN;
LOCK TABLE transactions IN ACCESS EXCLUSIVE MODE;
SELECT format(
    'ALTER SEQUENCE transactions_id_seq RESTART WITH %s',
    GREATEST(
        COALESCE((SELECT MAX(id) FROM transactions), 0) + 1,
        last_value + is_called::int
    )
)
FROM transactions_id_seq
\gexec
COMMIT;
```

Use the affected table, key column and owned sequence for each explicit-ID
import. Obtain the sequence name with `pg_get_serial_sequence('table', 'column')`.
Full custom-format restores include sequence state, which should also be checked
against the imported maximum keys before applications resume.

## Season and member configuration

NABL seasons and APBA card-set years are tracked separately. The league season
configuration distinguishes preparation, offseason transaction activation, active play,
and closed seasons. A future draft can be prepared while the current season is being
played. Migration initialization uses the existing year-change and Opening Day markers
and future draft years; it preserves the historical transactions, draft picks and dates.
The current transaction and play years are resolved independently. The Season admin
shows the configured lifecycle, with changes reserved for guided management workflows.

Existing member records remain independent from Django authentication. Authorized
account administrators can explicitly associate a verified Django login with a member
using the Member accounts admin. Ordinary members' team scope is based on the linked
member's recorded ownership and participation in the selected season. Account links
are never inferred from names or email addresses. Feature-specific write permissions
and phase validation will be enforced by the commissioner and member workflows as
those are implemented.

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

### Player identity sources

The APBA preview uses pinned Chadwick identity crosswalks and Retrosheet
completed-season appearance evidence, with Baseball-Reference as the external
identity anchor. See [source setup](files/identity/README.md). The resolver uses
the carded MLB year and last actual regular-season MLB club. Lahman remains
available for other historical years and the metadata preview
([source setup](files/lahman/README.md)). News resolution
uses the candidate index for manual review. Reviewed creation and metadata
operations are transactional and preserve established NABL identifiers and names.
The development Management card workflow uses these services to save reviewed
proposals and apply them transactionally. News attachment and metadata apply
remain separate planned workflows.

### Shared site layout (redesign)

Start the development site with `./nabl/bin/django-start.sh --settings=nabl.settings_dev`
and open `http://127.0.0.1:8000/`. The Midnight Navy layout provides public standings,
team lists and roster pages with current and historical NABL season selection. The
current playing season is the default, and preparation-only future seasons are excluded
from public selection. Roster rows use seasonal assignments and current player metadata.
Member identities and contact fields are excluded from these public pages.

Sign in at `/accounts/login/` using an existing Django account. The My Team shortcut
appears only for an explicitly linked owner with a team participating in the current
playing season. It links to the read-only team roster. Management preview links appear
only under development settings for staff with the applicable player/card view
permissions. The approved menus will gain additional links as their real feature
screens are implemented. Password recovery, invitations, the member directory,
reporting, and the full Commissioner/Secretary permissions remain feature work.

### Development Management prototype

Start the site with `./nabl/bin/django-start.sh --settings=nabl.settings_dev`,
then sign in through the site or Django admin and open `http://127.0.0.1:8000/management/`.
Card previews require staff access and view permissions for players and cards;
metadata previews require staff access and player view permission.

- Upload an existing headerless UTF-8 CSV from `files/cardedlists/` and enter its
  MLB card year (for example, 2025). The preview checks the verified season
  snapshot, linked cards, duplicates, and candidate evidence. Upload the annual
  APBA 900-card base-set PDF directly; the year and revision are read from its
  title and the preview displays the following NABL season. The parser validates
  five pages, six team columns per page and 30 players per team. Changed formats
  require review. A source fingerprint is displayed for verification.
- Preview career years and position for all players or comma-separated NABL IDs.
  Select individual changed records or all visible proposals and review the
  confirmation. The approved position rule is most games at an individual
  position in the latest observed MLB season, with ties held for review.
- For card rows needing manual review, enter the Baseball-Reference player ID
  (preferred), an optional NABL player ID, and notes about what you found.
  Staff with the additional `player.apply_card_import`, `player.add_players`, and
  `player.add_cardedplayers` permissions can reopen saved uploads, select rows,
  save decisions, or use the import summary below the list to apply selected
  and previously saved decisions in one transaction. Applied receipts drive
  the displayed results and status filters.
  Re-uploading identical source bytes with the same verified source version
  reopens the saved import.
  Manual review rows show the proposed player and card decision. Choosing or
  editing a decision selects it for the bulk save action below the list.
  Failed validation identifies the affected row and retains the selected choices.
  Accepting the suggested identity uses the displayed source explanation
  automatically; additional notes are optional. Choosing a different identity
  requires notes, and tied positions need a reviewed leading position. Hold selected observations with a reason to exclude them
  from apply while retaining their review history. Applied decisions preserve the printed APBA observation,
  source version, selected identity, reviewer, and resulting player/card IDs.
  Existing card conflicts and duplicate observations require separate correction.
  Apply rechecks saved choices against the current source and database.
  Run the additive player migration before using the workflow locally.
  The card source covers 2022, 2025 and 2026 with
  Chadwick/Retrosheet; Lahman covers other historical years and metadata
  through 2025.
