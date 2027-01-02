# Repository Guidelines

Chintu (Conversational Hands-free Interface to Networked Terminals & Utilities) is an Android voice companion that talks over Tailscale to a daemon on the owner's Mac or Ubuntu machines, where a Claude Agent SDK runtime performs tasks. The repository holds the phone app, the gateway daemon, the agent adapters, the desktop tray app, the shared wire contract, packaging and the design documents. `README.md` is the entry point and stays short; the guides for users are `docs/17-what-you-need.md` to `docs/20-troubleshooting.md`; `docs/07-decisions-and-sources.md` is the decision register.

## Project Structure

| Path | What lives there |
| --- | --- |
| `apps/android/` | Kotlin app (API 31+): speech, audio routing, pairing, activity and note modes; `tools/android.py` provisions a workspace-local SDK and Gradle |
| `apps/desktop/` | Python tray app for macOS and GNOME: phone presence, QR pairing, gateway supervision, Tailscale Serve, revocation |
| `services/ataria/` | Ataria engine (D25, `docs/13-ataria.md`): profile schema and loader, template renderer, leak check, bundled prompt templates in `src/chintu_ataria/defaults/`. Personal values come only from the owner's local `ataria.json`; `examples/profile.sam.json` is fictional |
| `services/gateway/` | FastAPI gateway on loopback with SQLite task store, pairing, local-proof endpoints and voice notes; `src/chintu_gateway/web/` is the web app for iPhone, iPad and browsers (`docs/16-iphone-and-ipad.md`), plain JavaScript without libraries |
| `packages/agent-adapters/` | Claude Agent SDK adapter, execution-profile confinement and the scripted fixture |
| `contracts/` | OpenAPI 3.1 contract, adapter protocol and wire examples; `scripts/check_contract.py` validates them |
| `tests/` | Integration tests across gateway and adapters; `tests/e2e/` holds the end-to-end scenarios in YAML and their runner (`docs/21-end-to-end-tests.md`) |
| `packaging/`, `scripts/package/` | APK, macOS app bundle and Debian package builds; `.github/workflows/release.yml` publishes them |
| `deploy/`, `config/` | launchd and systemd units, example operator configuration |
| `docs/` | Numbered design documents, validation records and release notes |

## Build and Test

```sh
make bootstrap                              # uv venv + hash-pinned requirements-dev.lock + editable packages
make PYTHON=.venv/bin/python test demo      # contract, gateway, adapters, integration, Android core logic
.venv/bin/python -m unittest discover -s apps/desktop/tests
python3 apps/android/tools/android.py build :app:assembleDebug :app:lintDebug
scripts/package/build-apk.sh | build-dmg.sh | build-deb.sh
```

`make test-android-core` needs `JAVA_HOME` pointing at a JDK 17 or 21. Gradle and the Android SDK are fetched into `apps/android/.tooling/` and are never taken from `PATH`. CI (`.github/workflows/verify.yml`) runs the Python suites and the Android build on every push and pull request.

## Conventions

- Python 3.12, standard library first, `unittest` for tests, no formatter or linter configured; keep modules small and functions pure where the tray or the gateway renders state from them.
- Kotlin for Android with procedural Canvas drawing and no third-party UI libraries; keep short questions as in-app sheets and full-screen views as in-app pages (`MainActivity.Page`) with ‹ and the back gesture (D43).
- Every HTTP route must exist in `contracts/openapi.json` first; the gateway validates payloads against it and the checker runs in CI. Every route also needs an end-to-end scenario in `tests/e2e/scenarios/`.
- Documents follow the `NN-kebab-case.md` pattern with requirement IDs (`FR-01`, `NFR-01`) and decision IDs (`D1`); keep confirmed facts, proposals and measured evidence distinct. Record behaviour changes in the validation matrix of `docs/06-delivery-plan.md`.

## Versions and Releases

The root `VERSION` file is the single version (`X.Y.Z`, or `X.Y.Z-rcN` for a release candidate, published as a GitHub pre-release); the Android `versionName`, `chintu_desktop.__version__` and `chintu_ataria.__version__` match it as written and the four `pyproject.toml` files use the PEP 440 spelling (`X.Y.ZrcN`); `tests/test_release_versions.py` checks this. Tagging `v<version>` builds and publishes the packages. See `docs/11-packaging-and-releases.md`.

## Commits and Pull Requests

Concise imperative subjects (`Harden local endpoints`, `docs: clarify cancellation outcomes`), no attribution trailers. Pull requests describe the change, the affected requirement or decision IDs, the validation performed and open questions; include screenshots for UI changes.

## Security and Scope

Never commit credentials, keystores, dictated notes, databases or raw audio; `.gitignore` covers `var/`, `*.jks`, `notes/` and `*.sqlite3`. Local endpoints require the per-start secret in `var/local.secret`; `inspect` and `develop` profiles are workspace-confined through the PreToolUse hook. Keep task-scoped authorisation and the distinction between stopping speech and cancelling execution as the design documents specify. Report vulnerabilities as described in `SECURITY.md`.

Ataria templates and code must hold no personal information: a name, client, host, path, number or address that belongs to a real person is a profile value (`{{ owner.name }}`), never text. `services/ataria/tests` scans the package for email addresses, phone numbers, home paths and tailnet hosts; set `ATARIA_DENY_FILE` to a local list of your own names and hosts (never committed) to check those too before pushing.
