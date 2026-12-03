# Continuous integration and delivery

## Purpose

The CI pipeline is the quality gate for changes proposed to `main`. It runs for pull requests targeting `main` and after commits land in `main`. The repository remains private, and application deployment is deliberately not automated yet.

## Continuous integration

The workflow is `.github/workflows/ci.yml`.

| Check | Runtime | Purpose |
| --- | --- | --- |
| SQLite | Python 3.15, Ubuntu 24.04 | Fast local-mode compatibility and the full non-locking test suite |
| PostgreSQL integration | PostgreSQL 18, Python 3.12–3.15 | The full suite against the production database engine, including row-lock/concurrency tests |

Both jobs install Tesseract with English and Spanish language data, install the pinned packages from `requirements.txt`, run `pip check`, compile the Python source, run Django system and migration checks, apply migrations, and execute pytest.

The PostgreSQL job sets `DOCOPS_TEST_POSTGRES=1` and uses an isolated, disposable PostgreSQL service with CI-only credentials. Those credentials are not production secrets and must never be reused outside CI. The PostgreSQL job is important: SQLite skips tests that require PostgreSQL row locks.

### Local reproduction

From the repository root, with the project virtual environment and Tesseract language packs installed:

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python -m pip check
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
& $python manage.py migrate --noinput
& $python -m pytest -q
```

To run the PostgreSQL integration suite, start the isolated local PostgreSQL instance and load its environment first, then set:

```powershell
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

The exact connection settings must point to a disposable test database. Never point pytest at a production database.

## Pull-request process

1. Keep `main` as the stable integration branch.
2. Create a short-lived branch for each change, for example `feature/template-permissions` or `fix/upload-validation`.
3. Push the branch and open a pull request targeting `main`.
4. Review the change, migration impact, privacy/security implications, and all CI results.
5. Merge only when every required CI job is green and the PR is mergeable. Preserve the commit graph with a merge commit; do not rewrite or force-push shared history.
6. Delete the merged feature branch. Keep `main` as the long-lived branch.

Expected CI job names for future required-status-check configuration:

- `SQLite / Python 3.15`
- `PostgreSQL / Python 3.12`
- `PostgreSQL / Python 3.13`
- `PostgreSQL / Python 3.14`
- `PostgreSQL / Python 3.15`

### Main-branch protection

CI reporting and branch protection are separate controls. The current repository is private and the current GitHub plan does not expose private-repository rulesets/branch protection. Until a plan that supports private branch protection is available, CI results are visible but are not an enforced technical block against a direct push or merge. Keep `main` changes flowing through reviewed pull requests manually; do not describe this as enforced protection.

When private branch protection is available, configure `main` to:

- Require a pull request before merging.
- Require all five CI status checks listed above.
- Require the branch to be up to date before merging.
- Block force pushes and branch deletion.
- Require conversation resolution.
- Allow merge commits (to preserve the repository's history).

Do not enable a rule that requires an approval from another person while this is a single-maintainer workflow unless a second reviewer is actually available.

## Continuous delivery: intentionally not enabled

There is no deployment workflow because a production hosting target, deployment identity, and production environment have not been selected. More importantly, the shared-server product mode is still explicitly marked as planned: workspace isolation, invitations/memberships, role enforcement, and a durable multi-worker-safe OCR queue remain release gates. CI passing does not make shared-server mode production-ready.

Before enabling CD, define and test:

- The actual hosting target, network topology, reverse proxy, TLS and private database connectivity.
- A dedicated least-privilege deployment identity and environment-scoped secrets.
- A protected GitHub environment (for example, `production`) with required approvals.
- A tagged release process and an immutable artifact/image with a recorded digest.
- A backup taken before migrations, a tested restore, health checks, and a documented rollback procedure.
- A migration strategy that is compatible with the currently deployed application during rolling or staged updates.

When those conditions are met, deployment should run only for a reviewed version tag or an approved release, never for arbitrary pull-request code. Pull-request workflows must not receive production secrets.

## Security and data handling

- Workflows request only `contents: read`; no deployment token or write permission is exposed to test jobs.
- Third-party actions are pinned to full commit SHAs and their upstream release versions are recorded in comments. Dependabot monitors action updates.
- CI uses only synthetic data and ephemeral databases.
- Do not upload PDFs, database dumps, extracted customer data, local environment folders, or credentials as workflow artifacts.
- Never run untrusted pull-request code in `pull_request_target`.
- Keep local/server deployment credentials outside Git and GitHub workflow files.
