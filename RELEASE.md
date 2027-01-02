# Release & Versioning Runbook

## Single Source of Truth (All 5 CI-Enforced Version Locations)
Every SemVer release tag (`vX.Y.Z`) must keep all five version-stamped locations in lockstep:

1. `/VERSION` — prefixed form, e.g. `v1.11.1`
2. `/joshua_os/VERSION` — same prefixed value (`tests/test_cli.py` enforces root ↔ engine parity)
3. `/pyproject.toml` → `[project] version` — bare PEP 440 form, e.g. `1.11.1` (`tests/test_packaging.py` & `.github/workflows/release.yml` enforce parity)
4. `/joshua_os/joshua_os_docs/SCRIPT_MAP.md` (title line) & `/joshua_os/joshua_os_docs/*.md` manual version stamps — prefixed `v1.11.1` (`tests/test_docs_sync.py` enforces parity)
5. `/CHANGELOG.md` — section header `## [vX.Y.Z] - YYYY-MM-DD` (`tests/test_cli.py::test_semver_ga_posture` enforces parity)

Whenever `AGENTS.md` or any file under `joshua_os/joshua_os_docs/` changes, you **must** also re-bake `/joshua_os/assets/default_lance` before committing (`tests/test_docs_sync.py::test_default_lance_seed_synced_with_agents_and_manuals` enforces seed parity):
```bash
./joshua_os/venv/bin/python3 joshua_os/.aim_core/bootstrap_brain.py --seed-default-lance
```

## Scheme & Lineage
Semantic Versioning `MAJOR.MINOR.PATCH`:

- **MAJOR** — breaking changes to CLI, config format, or MCP contract.
- **MINOR** — backward-compatible features.
- **PATCH** — backward-compatible fixes.

Versions only ever increase. `v1.4.0`–`v1.7.0` are historical tags from a pre-reset era (March 2026); the active SemVer GA lineage is `v1.0.0` → `v1.1.x` → `v1.2.1` → `v1.8.0` → `v1.9.0` → `v1.9.1` → `v1.10.0` → `v1.11.0` → **`v1.11.1`** (Apache-2.0 + `NOTICE`, published live on PyPI).

**Why `v1.8.0` leaped from `v1.2.1`:** the inaugural public PyPI release intentionally stepped above legacy pre-reset tags (`v1.4.0`–`v1.7.0`) as a **MINOR** (backward-compatible) release, recorded in `CHANGELOG.md`. Do not reuse or lower a published version.

## Cutting a Release
1. Inside an isolated worktree (`./aim fix <id>`), bump all 5 version locations (`VERSION`, `joshua_os/VERSION`, `pyproject.toml`, `joshua_os/joshua_os_docs/` stamps, and `CHANGELOG.md`) and re-bake `joshua_os/assets/default_lance`:
   ```bash
   ./joshua_os/venv/bin/python3 joshua_os/.aim_core/bootstrap_brain.py --seed-default-lance
   ./joshua_os/venv/bin/python3 -m pytest tests/ -W error::DeprecationWarning
   ```
2. Commit and promote to `main` (`../../aim promote --yes`), then wait for **both** `.github/workflows/smoke-test.yml` (Ubuntu Python `3.10`/`3.12`, macOS `3.12`, Windows `3.12`, `ruff`, `pip-audit`) and `.github/workflows/gitleaks.yml` to pass on `main`.
3. Tag and push:
   ```bash
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```
4. `.github/workflows/release.yml` automatically:
   - verifies `GITHUB_REF_NAME == VERSION == joshua_os/VERSION == v<pyproject.toml>`,
   - builds sdist, PEP 639 wheel (`LICENSE` + `NOTICE` bundled), and deterministic `release-assets/aim-joshua-vX.Y.Z.zip` (`git archive`),
   - runs `twine check`, installs the built wheel into a clean temporary virtualenv, smoke-tests `aim --help` & `mcp_lancedb:main`, and runs the full `pytest` suite prior to publish (`#192`),
   - publishes `dist/*` to PyPI via **Trusted Publishing** (OIDC, environment `pypi`, zero stored API tokens),
   - generates `SHA256SUMS.txt` covering the wheel, sdist, and deterministic `.zip` archive (verified fail-closed by `aim update`, `#144`/`#192`), and creates/updates the GitHub Release idempotently.
5. After PyPI publish succeeds, sync the local shared MCP engine (`./aim engine sync`).

## Trusted Publisher Configuration (Active on PyPI)
- **PyPI Project:** https://pypi.org/project/aim-joshua/
- **Owner / Repo:** `BrianV1981` / `aim-joshua`
- **Workflow / Environment:** `release.yml` / `pypi` (OIDC `id-token: write`)
- **Console Entrypoints:** `aim` (`aim_cli:main`), `aim-vessel` (`aim_vessel:main`), and `aim-joshua-mcp` (`mcp_lancedb:main`)
