# Release & Versioning Runbook

## Single Source of Truth
The version lives in exactly two places and **must match**:

- `/VERSION` — prefixed form, e.g. `v1.8.0`
- `/joshua_os/VERSION` — same value (a test enforces root ↔ engine parity)
- `/pyproject.toml` → `[project] version` — bare PEP 440 form, e.g. `1.8.0`

`tests/test_packaging.py` and `.github/workflows/release.yml` both fail if the tag, `VERSION`, or `pyproject.toml` drift. The git tag must be `v<version>` (e.g. `v1.8.0`).

## Scheme
Semantic Versioning `MAJOR.MINOR.PATCH`:

- **MAJOR** — breaking changes to CLI, config format, or MCP contract.
- **MINOR** — backward-compatible features.
- **PATCH** — backward-compatible fixes.

Versions only ever increase. `v1.4.0`–`v1.7.0` are historical tags from a pre-reset era (March 2026); the current lineage is `v1.0.0` → `v1.1.x` → `v1.2.1` → `v1.8.0`.

**Why `v1.8.0`:** the first public PyPI release intentionally leaps from `v1.2.1` to `v1.8.0` so the published package is numerically above every legacy tag (`v1.7.0` included). This is a **MINOR** (backward-compatible feature) release, not a breaking one; the jump is a naming/ordering decision, recorded in `CHANGELOG.md` under `v1.8.0`. Do not reuse or lower a published version.

## Cutting a Release
1. Bump both files to the same version:
   - `VERSION` → `vX.Y.Z`
   - `pyproject.toml` → `X.Y.Z`
2. Update `CHANGELOG.md`.
3. Commit and promote to `main` as usual (`./aim fix <id>` → `./aim promote --yes`).
4. Tag and push:
   ```bash
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```
5. `.github/workflows/release.yml` then:
   - verifies tag == `VERSION` == `pyproject.toml`,
   - builds sdist + wheel,
   - runs `twine check`,
   - publishes to PyPI via **Trusted Publishing** (OIDC, no API token),
   - creates a GitHub Release with the artifacts.

## One-Time PyPI Setup (Operator)
1. Create a PyPI account at https://pypi.org (enable 2FA).
2. Verify the project name `aim-joshua` is reserved by publishing once **or** via a pending publisher.
3. Add a **Trusted Publisher** on PyPI with:
   - Owner: `BrianV1981`
   - Repository: `aim-joshua`
   - Workflow: `release.yml`
   - Environment: `pypi`
4. In GitHub → Settings → Environments, create an environment named `pypi` (optionally require approval).

Until these exist, the release workflow will fail at the publish step — that is safe and expected.

## Package Name
`aim-joshua` (PyPI normalizes `-`/`_`, so `aim-joshua` == `aim_joshua`). Console scripts: `aim` and `aim-joshua-mcp`.
