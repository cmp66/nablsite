# NABL site repository guidance

This is the Django site for NABL. Start with [README.md](README.md) for setup, local execution, and dependency management. The Django project and its league, player, draft, stats, and rotowire apps are under `nabl/`.

## How we work

- **Branches.** Use one branch per piece of work, created from an up-to-date `main`. Keep related follow-ups on that branch until it is pushed and the user has merged the PR. Before creating a branch, check the current branch, working tree, and `git branch --no-merged main`. Preserve existing work and follow any explicit user direction about the branch. The user opens and merges the PR. After the merge, switch to `main`, pull, and delete the merged local branch.
- **Commits and pushes.** Leave completed changes uncommitted for user review. Commit and push when asked. Include the session-provided Co-Authored-By line in commit messages when available. Review `git status` and stage only intended changes. Keep secrets, local environment files, editor settings, and ignored generated data out of commits. Some files under `files/` are tracked project inputs, so inspect their role before changing them.
- **Tests while working, full run once.** Run focused Django tests for the affected apps or test cases during development. Add regression tests for changes in behavior. Run formatting, lint, and relevant tests before each code commit. Run the full Django test suite once on the final version before pushing a code branch, and fix any failures introduced by the branch. Use the existing test runner and project configuration.
- **Document as you go.** Update the README when setup, commands, configuration, or dependencies change. Document new workflows alongside the existing project documentation. Keep larger work items and their handoffs in `.plans/`, which is ignored by Git. When resuming work, read the relevant handoff first and update it at stopping points or phase changes.
- **Assumptions.** Clearly identify estimates, manually chosen thresholds, and assumptions that affect league operations or data processing.
- **Next action.** At the end of each completed work item, include one concise, concrete recommended next action, or say that no useful follow-up remains. For work spanning sessions, record it in the relevant plan or handoff.

## Development environment

- Use Python 3.14 and `uv` with the repository's `pyproject.toml` and `uv.lock`. Set up with `uv sync` and install hooks with `uv run pre-commit install`.
- Run Django commands from `nabl/` because the code uses paths relative to `../files/`.
- `nabl.settings` uses the `nablprod` PostgreSQL service. `nabl.settings_dev` uses `nabldev`. Use the development settings for local database-backed development and testing. Credentials and service definitions are managed outside the repository. `manage.py check` can run without a database connection.
- Use `uv add` or `uv add --dev` for dependency changes and commit both `pyproject.toml` and `uv.lock`. Follow the README's dependency pinning and package release-age guidance. Validate lockfile changes with `uv lock --check`.

## Checks

Run these from the repository root for Python code changes, limiting formatting and linting to the affected files during development when appropriate:

```bash
uv run black --check nabl
uv run flake8 nabl
```

Run the following Django checks from `nabl/` using the development settings:

```bash
uv run python manage.py check --settings=nabl.settings_dev
uv run python manage.py test player --settings=nabl.settings_dev
uv run python manage.py test --settings=nabl.settings_dev
```

The `player` test command is an example of a focused check. Select the affected app or test case for the current change. The last command runs the full suite. Database-backed tests require the locally configured development database service and test database permissions. Report any checks blocked by unavailable local configuration.

Use the repository's existing Black, Flake8, and pre-commit configuration. Review generated migrations when changing Django models and include the intended migrations with the corresponding model changes.
