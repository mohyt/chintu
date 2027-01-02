# Chintu

**C**onversational **H**ands-free **I**nterface to **N**etworked **T**erminals & **U**tilities. Your voice. Your computers.

Chintu is a personal assistant that gets real work done on your own Mac or Ubuntu computer. Speak to it from your Android phone, or use the web app on an iPhone, iPad or browser. An agent on your computer does the work with your own Claude sign-in, and the Android app reads a short answer back to you.

<p>
  <img src="docs/images/install/phone-4-home.png" width="220" alt="Chintu home screen: purple orb, greeting and an Add a computer link">
  <img src="docs/images/install/phone-7-reply.png" width="220" alt="Home screen while Chintu speaks the reply, with the Stop speaking button">
</p>

## What it can do

- **Answer and act by voice:** "What's in my Downloads folder?", "Find the PDF I saved yesterday."
- **Take notes** straight into Markdown files on your computer.
- **Use your mail, calendar and Slack,** through the connectors set up in Claude Code there.
- **Work through a board of cards:** tasks, code changes with a review, and questions to a squad of agents (Claude, Codex, Grok).
- **Control the computer's screen** while you talk. Risky steps wait for your tap. Off by default.
- **Prepare your day** with Ataria, a daily board built from your own sources.

## Get started

1. **Check [what you need](docs/17-what-you-need.md)** for your phone, tablet and computer. In short: Tailscale on every device, Claude Code on the computer, and a Mac with Apple silicon, Ubuntu 24.04 or 26.04, or Debian 13.
2. **Install on the computer,** in a terminal:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
   ```

   The latest final release is v0.6.0. The iPhone and iPad web app, squads, Live and screen control come with 0.7.0; add `-s -- --pre` after `bash` to get its newest test release.
3. **Get the app.** Android: the APK from [Releases](https://github.com/mohyt/chintu/releases), of the same version. iPhone, iPad or a browser: nothing to install.
4. **Pair them** with the QR code from the Chintu icon in the menu bar or top bar.

[Install and pair](docs/18-install-and-pair.md) has every step with pictures.

## Guides

| Guide | What is in it |
| --- | --- |
| [What you need](docs/17-what-you-need.md) | Requirements for Android, iPhone, iPad, Mac, Ubuntu and Debian, and for each optional extra |
| [Install and pair](docs/18-install-and-pair.md) | Installing, upgrading, pairing, a computer without a desktop, uninstalling |
| [Using Chintu](docs/19-using-chintu.md) | Chats, notes, wake word, other agents, screen control, permission profiles, Ataria |
| [iPhone, iPad and browsers](docs/16-iphone-and-ipad.md) | The web app: what works and what doesn't |
| [The board](docs/15-board.md) | Cards, coding cards, squads, limits and trust |
| [Screen control](docs/14-screen-control.md) | What it sees, what it asks, and Live |
| [Ataria](docs/13-ataria.md) | How the daily board works |
| [Troubleshooting](docs/20-troubleshooting.md) | Common problems, logs, and where files are kept |
| [Release notes](docs/releases/) | What changed in each version |

## How it works

```mermaid
flowchart LR
    phone["Phone<br/>Chintu app<br/>(speech to text, text to speech)"]
    subgraph computer["Your Mac or Ubuntu computer"]
        serve["Tailscale Serve<br/>https://&lt;computer&gt;.&lt;tailnet&gt;.ts.net"]
        tray["Chintu Desktop tray"]
        gateway["Gateway<br/>127.0.0.1:8765"]
        agent["Claude Agent SDK<br/>(your Claude sign-in)"]
        files["Your files and tools"]
        tray -. supervises .-> gateway
        serve --> gateway --> agent --> files
    end
    phone -- "HTTPS over your tailnet" --> serve
    gateway -- "reply, spoken on the phone" --> phone
```

The Android app turns your speech into text and sends only the text. The gateway on the computer stores the task, runs it through the agent and returns the result. The Chintu icon in the menu bar or top bar starts the gateway, shows whether the phone is connected, and shows the pairing code.

## Security and privacy

- The phone talks to a computer only over your tailnet through Tailscale Serve; the gateway binds to loopback and is never exposed to the internet.
- The tray and local pages prove themselves to the gateway with a secret that is regenerated on every gateway start.
- Each phone gets its own token, which expires after 30 days without use (you can change that), and revocation from the tray. Pairing the same phone again keeps its chats and notes. Tasks are isolated per phone.
- Result notifications are private on the lock screen.
- The default permission is read-only. [Permission profiles](docs/19-using-chintu.md#permission-profiles) decide what else a chat may do; `inspect` and `develop` are confined to the workspace by a hook that checks every tool call and, for commands, the operating system's sandbox.
- In the Android app, speech is recognised on the phone when its speech service supports that, as most do; otherwise the phone's own service is used. In the web app, the browser's own recognition may send sound to its maker. Chintu itself sends text to your computer, never sound.
- What the agent reads goes to Claude, as in Claude Code. With Codex, Grok or the decision model turned on, what they are given goes to their makers.

Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## For developers

| Path | What lives there |
| --- | --- |
| [`apps/android/`](apps/android/README.md) | Kotlin app (API 31+): speech, audio routing, pairing, activity and note modes |
| [`apps/desktop/`](apps/desktop/README.md) | Python tray app for macOS and GNOME: presence, QR pairing, gateway supervision, Tailscale Serve, revocation |
| [`services/gateway/`](services/gateway/README.md) | FastAPI gateway on loopback with SQLite task store, pairing, local-proof endpoints and voice notes |
| [`packages/agent-adapters/`](packages/agent-adapters/README.md) | Claude Agent SDK adapter, execution-profile confinement and the scripted fixture |
| [`contracts/`](contracts/) | OpenAPI 3.1 contract, adapter protocol and wire examples |
| [`tests/`](docs/21-end-to-end-tests.md) | Integration tests across gateway and adapters, and the end-to-end scenarios in YAML |
| `packaging/`, `scripts/package/` | APK, macOS app bundle and Debian package builds |
| [`deploy/`](deploy/README.md), `config/` | launchd and systemd units, example operator configuration |
| [`docs/`](docs/) | Numbered design documents, validation records and release notes |

Build and test (Python 3.12, `uv`, and a JDK 17 or 21 for the Android core checks):

```sh
make bootstrap                                          # uv venv + hash-pinned requirements-dev.lock
make PYTHON=.venv/bin/python test demo                  # contract, gateway, adapters, integration, end-to-end scenarios, Android core logic
.venv/bin/python -m unittest discover -s apps/desktop/tests
python3 apps/android/tools/android.py build :app:assembleDebug :app:lintDebug
```

The Android helper fetches Gradle and the SDK into `apps/android/.tooling/`; see [the Android README](apps/android/README.md). CI ([verify.yml](.github/workflows/verify.yml)) runs the Python suites and the Android build on every push and pull request.

- **Contract first.** Every HTTP route must exist in [`contracts/openapi.json`](contracts/openapi.json) before it is implemented; the gateway validates payloads against it and [`scripts/check_contract.py`](scripts/check_contract.py) checks it in CI. See the [API guide](docs/08-api-contract.md) and the [adapter protocol](contracts/adapter-protocol.md).
- **Packaging and releases.** The root `VERSION` file is the single version; tagging `v<version>` builds and publishes the APK, disk image and Debian packages. See [packaging and releases](docs/11-packaging-and-releases.md).
- **Design documents.** [Requirements](docs/01-requirements.md), [architecture](docs/02-architecture.md), [voice and Android](docs/03-voice-and-android.md), [agents and contracts](docs/04-agents-and-contracts.md), [security and operations](docs/05-security-and-operations.md), [delivery plan](docs/06-delivery-plan.md), [decisions and sources](docs/07-decisions-and-sources.md), [setup and first demo](docs/09-setup-and-first-demo.md), [the Chintu experience](docs/10-chintu-experience.md), [OKF data layer](docs/12-okf-notes.md), [Ataria plan](docs/13-ataria.md), [screen control plan](docs/14-screen-control.md), [the board](docs/15-board.md). Contributor conventions are in [AGENTS.md](AGENTS.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 Mohit Srivastava.
