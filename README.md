# Chintu

**C**onversational **H**ands-free **I**nterface to **N**etworked **T**erminals & **U**tilities. Your voice. Your computers.

- [Why Chintu exists](#why-chintu-exists)
- [How it works](#how-it-works)
- [What you need](#what-you-need)
- [Install](#install): [phone](#phone-android), [Mac](#mac-apple-silicon), [Ubuntu / Debian](#ubuntu--debian)
- [Pair your phone with a computer](#pair-your-phone-with-a-computer)
- [Using Chintu](#using-chintu) and [permission profiles](#permission-profiles)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [Security and privacy](#security-and-privacy)
- [For developers](#for-developers)

## Why Chintu exists

Chintu is a personal voice assistant in the style of Jarvis. It runs on your Android phone and gets real work done on your own computers, a Mac or an Ubuntu machine. You speak, Chintu sends what you said to one of your computers, a Claude Agent SDK runtime on that computer does the work with your own Claude sign-in, and Chintu reads a short answer back to you.

Typical asks:

- "What's in my Downloads folder?" or "Find the PDF I saved yesterday."
- "Chintu, take a note" or the ✎ button (dictation straight into a Markdown file on the computer, kept current as you speak), then later "Summarise my notes from today."
- Mail, calendar, Slack and quick web research through the connectors and MCP servers set up for Claude Code on that computer. These need the `desktop` profile, see [permission profiles](#permission-profiles).

It is private by design:

- The phone reaches your computers only over your own [Tailscale](https://tailscale.com) tailnet, through Tailscale Serve (HTTPS, tailnet only). Nothing is exposed to the internet.
- The gateway on each computer listens on `127.0.0.1` only.
- Speech recognition and playback happen on the phone with Android's on-device speech services. No third-party speech API is used.
- Permission profiles keep a voice instruction from changing things by accident: the default profile is read-only.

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

The phone turns your speech into text and sends only the final transcript. The gateway stores the task, runs it through the agent and returns the result, which the phone speaks. The tray app (menu bar on macOS, top bar on GNOME) starts the gateway, shows whether the phone is connected, turns on Tailscale Serve and shows the pairing QR code.

## What you need

- An Android 12 or newer phone.
- [Tailscale](https://tailscale.com/download) on the phone and on every computer, signed in to the same tailnet. In the [Tailscale admin console](https://login.tailscale.com/admin/dns) turn on **MagicDNS** and **HTTPS certificates**; Tailscale Serve needs both.
- On each computer, a Claude Code sign-in: install [Claude Code](https://docs.claude.com/en/docs/claude-code) and run `claude` once to log in. The gateway uses the same `~/.claude` credentials.
- A supported computer: a Mac with Apple silicon, or Ubuntu 24.04 or 26.04 or Debian 13 on amd64 or arm64.

## Install

Packages are published on [GitHub Releases](https://github.com/mohyt/chintu/releases/latest). The latest release is v0.6.0.

### Phone (Android)

1. On the phone, open <https://github.com/mohyt/chintu/releases/latest>.
2. Scroll down to **Assets** and tap `chintu-<version>.apk`, then open the download.
3. If Android asks, allow your browser to install unknown apps.
4. Google Play Protect may say it has not seen this app before. Tap **Scan app** (or install anyway). The APK is signed with the project's release key, so later versions install over earlier ones.
5. Tap **Install** (or **Update** when an older Chintu is already installed).
6. Open Chintu and allow the microphone. To use the wake word, see [Wake word](#wake-word-chintu) below. Optional permissions: **Nearby devices** to use a Bluetooth headset, **coarse location** only to name your city in the greeting (read once per launch, never stored or sent), and **notifications** for results that finish while the app is in the background.

<p>
  <img src="docs/images/install/phone-1-release-page.png" width="200" alt="GitHub release page for Chintu 0.4.2 opened in the phone browser">
  <img src="docs/images/install/phone-2-assets.png" width="200" alt="Assets list of the release with chintu-0.4.2.apk among the downloads">
  <img src="docs/images/install/phone-4-home.png" width="200" alt="Chintu home screen after installing: purple orb, greeting and an Add a computer link">
</p>
<p>
  <img src="docs/images/install/phone-3b-play-protect.png" width="240" alt="Google Play Protect dialog: App scan recommended, with Scan app and Don't install app buttons">
  <img src="docs/images/install/phone-3c-looks-safe.png" width="240" alt="Google Play Protect dialog after the scan: This app looks safe, with an Install button">
  <img src="docs/images/install/phone-3a-update-prompt.png" width="240" alt="Android dialog asking Update this app? for Chintu, with Cancel and Update buttons">
</p>

### iPhone, iPad or a browser

Nothing to install: the computer serves a web app. On the computer choose **Show pairing QR**, then **iPhone, iPad or browser** (or run `chintu-desktop pair --web`), scan the code with the device's camera and add the page to the Home Screen. See [iPhone, iPad and browsers](docs/16-iphone-and-ipad.md) for the steps and what it can't do.

### Mac (Apple silicon)

1. Install Tailscale from the Mac App Store or [tailscale.com](https://tailscale.com/download/mac) and sign in.
2. In Terminal, run:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
   ```

   The installer downloads the disk image from the latest release, verifies its SHA-256, copies `Chintu.app` into `/Applications`, clears the quarantine flag (the app is ad-hoc signed, not notarized) and starts it in the menu bar. It ends with hints if Tailscale or the Claude Code sign-in is missing.

   On a first install it asks for the Chintu folder, your vault, where voice notes go, the folders and permissions the agent gets, and whether to start at login. `--no-setup` keeps the defaults, and `chintu-desktop setup` asks again later.
3. To start Chintu at login, run `/Applications/Chintu.app/Contents/MacOS/chintu-desktop install-autostart` once.

Manual alternative: download `Chintu-<version>-arm64.dmg` from [Releases](https://github.com/mohyt/chintu/releases/latest), open it, drag Chintu to Applications, and open it the first time with right-click, **Open**.

<!-- TODO: Mac screenshots (menu bar, Enable Tailscale Serve, pairing QR) -->

### Ubuntu / Debian

1. Install Tailscale and sign in: `curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`.
2. Open a terminal **on the computer itself** and run:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
   ```

   Run it in a real terminal: `sudo` has to ask for your password, which it cannot do over a non-interactive session. The installer verifies the package's SHA-256, installs the `.deb` with `apt`, creates the login item and starts the Chintu tray in the top bar.
3. On GNOME the tray icon needs the AppIndicator extension. Ubuntu ships it enabled; on other GNOME setups see [Troubleshooting](#tray-icon-missing-on-gnome).

**A computer nobody logs in to.** Without a desktop session there is no top bar, so the installer offers to run Chintu as a service instead (`--background` answers yes). The service starts with the computer, before anyone logs in, and does what the tray does: it runs the gateway and the Ataria engine, starts either again if it stops, and shares the gateway on your tailnet with Tailscale Serve. Pair a phone from a terminal with `chintu-desktop pair`, which prints the QR code. `chintu-desktop services` shows what runs. To set this up later: `chintu-desktop install-service --tailscale-serve`, then `sudo loginctl enable-linger $USER` once. Logging in to the desktop later is fine: the tray then only shows the service's state.

If the repository is private for you, the `curl` command answers 404. Install the [GitHub CLI](https://cli.github.com), run `gh auth login` with an account that has access, and use this instead; the installer downloads the package with the same sign-in:

```sh
gh api -H 'Accept: application/vnd.github.raw' repos/mohyt/chintu/contents/install.sh | bash
```

`curl … | bash -s -- --version 0.6.0` pins a version and `--pre` installs the newest test release (see `--help` for the rest). Running the same command later upgrades Chintu in place: it stops the running tray and gateway, installs, and starts them again. On a first install it also offers to set up [Ataria](#ataria-daily-board). The `.deb` bundles wheels for the system Python 3.12, 3.13 and 3.14, so it installs on Ubuntu 24.04, Ubuntu 26.04 and Debian 13.

<img src="docs/images/install/ubuntu-1-installer.png" width="700" alt="Terminal output of the one-line installer on Ubuntu: checksum verified, chintu-desktop 0.4.2 installed, login item created, Chintu running in the top panel">

## Pair your phone with a computer

On the computer:

1. Click the Chintu icon in the menu bar (Mac) or top bar (Ubuntu) and choose **Enable Tailscale Serve…**.
2. Choose **Confirm: expose the gateway to the whole tailnet**. This makes the gateway reachable from devices on your tailnet only, not from the internet. A notification confirms the tailnet address.
3. Choose **Show pairing QR**. A window titled "Pair \<Computer\>" shows a QR code. The code works once and expires after 10 minutes; **Refresh** makes a new one.

<p>
  <img src="docs/images/install/ubuntu-2-tray-menu.png" width="420" alt="Chintu tray menu on Ubuntu before Serve is on: Tailscale connected, Tailscale Serve off, Enable Tailscale Serve, Show pairing QR">
  <img src="docs/images/install/ubuntu-4-pairing-qr.png" width="300" alt="Pair Cobra window with the QR code blurred for this screenshot, a 10 minute countdown and Refresh and Close buttons">
</p>
<img src="docs/images/install/ubuntu-3-serve-enabled.png" width="520" alt="Notification from Chintu: Available within your tailnet, with the tailnet address of the computer">

On the phone:

1. Tap the computer selector at the bottom of the home screen (**Add a computer** before the first pairing).
2. Tap **Add a computer**, then **Scan the QR code shown by the computer**. The form fills in the address, name and one-time secret.
3. Adjust the spoken name or add voice aliases if you like, then tap **Save & connect**.

<p>
  <img src="docs/images/install/phone-5-add-computer.png" width="240" alt="Add a computer form on the phone with name, voice aliases, address, enrollment secret and the Scan the QR code shown by the computer button">
</p>

Without a desktop, run `chintu-desktop pair` on that computer, in a terminal wide enough for the QR code, and scan it the same way.

Pair each computer separately. After the first one, the other computers on your tailnet appear under "Also on your Tailscale network"; tap one to open its pairing form, then scan that computer's QR code. Switch between computers by voice, using their names or aliases: "Chintu, switch to my Mac" or "Chintu, connect me to Cobra".

## Using Chintu

- Tap the mic and speak. Chintu sends the final transcript to the selected computer and speaks the reply. The orb shows what is happening: listening, thinking (while the computer works) and speaking.
- **Chats remember.** Everything you say or type joins the current chat, and the agent keeps the context of that chat: follow-ups like "and the one before?" work. Tap **💬** beside the mic for your chats, listed like a messaging app with the newest first, and tap one to open it (hold 💬, or the mic, for the current chat). **‹** or the back gesture returns to the list and then to the home screen. In a chat, **🔊** mutes spoken replies (**🔇**) until you tap it again. Inside a chat you see the thread: every step the agent takes and its full reply stream in as it works. Type there, stop a running request, or tap a reply to hear it again.
- **New chat** (＋ at the top of the chat list or in a chat, or say "Chintu, new chat") starts a fresh session. Pick the folder the agent works in, the permission, the model and tags; say "Chintu, new chat in Downloads with sonnet" to choose by voice. **Continue a saved session** starts the chat from a copy of a Claude Code or Codex session saved in that folder. **Chats** lists earlier conversations on that computer and filters them by tag ("Chintu, tag this release", or **#** in the chat), and **Tools** shows the tools, MCP servers and skills the agent can use in the current chat.
- **Continue from a terminal.** Run `chintu-desktop control --install` once. Then type `/chintu-control` in a Claude Code session and close it with `/exit`; on the phone, start a new chat in the same folder and choose it under **Continue a saved session**. Take it back with `claude --resume <id>`. It works for sessions of the default `~/.claude` profile. In Codex, type `!chintu-desktop control` instead.
- **Open a phone chat in a terminal.** Run `chintu-desktop resume` on that computer and pick a chat, or name it: `chintu-desktop resume 2`, `chintu-desktop resume migration`. In Claude Code, `/chintu-resume` lists the same chats and `/chintu-resume 2` gives you the `/resume` line to type (`chintu-desktop control --install` adds it; run it again if you installed `/chintu-control` before). The phone waits until you `/exit`, then goes on with everything said in the terminal; its own thread shows only the phone's turns. `--copy` opens a copy instead, and the phone can go on at once. Codex chats open in Codex, from a plain terminal.
- **Ask several agents at once.** An *Ask a squad* card asks up to four agents, also on another computer (`chintu-desktop helper add Mac`), and merges their answers; see [the board](docs/15-board.md#squads).
- **Get draft pull requests.** `chintu-desktop github on` lets accepted code cards open them with this computer's `gh` sign-in; see [the board](docs/15-board.md#coding-cards-phase-3-first-part).
- **Use Codex as well as Claude.** Install Codex, sign in with `codex login`, then run `chintu-desktop codex on` on that computer and restart Chintu. It first tests, with programs and not with promises, that Codex cannot write outside its folder, read your keys and sign-ins, or use the network; only then is it switched on. New chat then offers **Codex** as the agent, and coding cards have it review what Claude wrote. Codex gets no web search, connected accounts or Full access here. After a Codex update, run the command again. `--models a,b` offers a choice of models.
- **Resuming safely.** After a quiet spell Chintu asks whether to continue the current chat or start a new one, and if the computer can't resume a chat's session it asks whether to start again with a recap of the chat or fresh. Answer by voice or with the buttons.
- **Stop speaking** stops the audio only. The task on the computer keeps running.
- **Notes** (✎ on the home screen, or "Chintu, new note called standup") dictate into a Markdown file on the computer, updated after every phrase. Say "finish note", or just "Chintu", or tap ✎ or the banner to save. Hold ✎ for your notes: tap one to continue it ("Chintu, continue note standup" also works) or hold it to move its file to the computer's Trash. Notes go to `00-Inbox/Notes` in your vault; change the folder from the notes list.
- **Quiet mode** (System settings) mutes spoken output and queues instructions; read the results in the chat, or in **System settings → Activity log**.
- **Automatic sending** is on by default. Turn it off in System settings to review each transcript before it is sent.
- **Hands-free while the app is open** (System settings) keeps listening between turns while Chintu is in the foreground.

### Wake word: "Chintu"

Turn on **Settings → Conversation → Wake word** to talk without touching the phone, even with the screen off or the phone locked.

1. Allow what Chintu asks for: microphone, notifications, **battery: unrestricted** (so Android does not stop the listener) and **Display over other apps** (so Chintu can open itself from the background or over the lock screen; without it you get a tap-to-talk notification instead).
2. A permanent notification, "Chintu is listening for its name", shows the listener is on. Its **Turn off** button stops it; switch it back on in Settings.
3. Say **"Chintu"**, wait for the short chime, then give the instruction. Pauses mid-sentence are fine: Chintu sends the instruction after about two seconds of quiet.

The wake word is recognised on the phone (Vosk, offline); no audio leaves the phone until you speak an instruction after the chime. While Chintu is listening or speaking the wake word is ignored, so stop a reply with the button. Android shows its green microphone indicator while the listener is on.

<p>
  <img src="docs/images/install/phone-6-instruction-accepted.png" width="240" alt="Home screen while a task runs: Cobra is working on it, Instruction accepted by Cobra">
  <img src="docs/images/install/phone-7-reply.png" width="240" alt="Home screen while Chintu speaks the reply: Here's what I found, with the Stop speaking button">
</p>

### Screen control (Ubuntu and Mac, off by default)

`chintu-desktop screen on` lets a chat see the windows on this computer and press and fill what is in them. Sending, deleting, paying, settings and anything unclear waits for your tap in the Android app or the [web app](docs/16-iphone-and-ipad.md). It refuses terminals, passwords, password managers and Chintu itself. The text of the windows it looks at goes to Claude; pictures of them only after `chintu-desktop screen on --pictures`. The Mac asks you to turn on Chintu under Privacy & Security, Accessibility; Ubuntu asks once whether chats may press keys. See [screen control](docs/14-screen-control.md) for what it can't do yet.
||||||| 4bd89f0
`chintu-desktop screen on` lets a chat see the windows on this computer and press and fill what is in them. Sending, deleting, paying, settings and anything unclear waits for your tap in the Android app or the [web app](docs/16-iphone-and-ipad.md). It refuses terminals, passwords, password managers and Chintu itself. The text of the windows it looks at goes to Claude. See [screen control](docs/14-screen-control.md) for what it can't do yet.

### Permission profiles

Each task runs under a permission profile that decides what the agent may do on the computer. The workspace is one of the folders you chose during setup; a new install starts with `work/` in the Chintu folder.

| Profile | What it can do | Available |
| --- | --- | --- |
| `inspect` (default) | Read and search files inside the workspace. Nothing is changed. | Always |
| `develop` | Also create and edit files and run commands, in a sandbox: changes stay in the workspace and the internet is closed except for domains you list. | Always |
| `desktop` (Full access) | Everything Claude Code can do on the whole computer, including connectors (mail, calendar, Slack), MCP servers and web search. | Only when allowed on that computer: **Allow Full access** in the tray, or `chintu-desktop full-access on` |

`inspect` and `develop` allow only file tools (and commands in `develop`), so connectors, MCP servers and web tools are refused there. Keys, sign-ins and Chintu's own files stay closed even inside the workspace. A hook checks every tool call and commands run in the system's sandbox; the exact guarantees and gaps are in [deploy/README.md](deploy/README.md#execution-profiles), which also explains [how to enable `desktop`](deploy/README.md#enabling-the-desktop-profile).

To switch: on the home screen tap the gear (⚙) to open System settings, open the permission profile dropdown and choose `develop`. The home screen then says "\<Computer\> is online in develop mode." The choice is per computer and remembered.

## Ataria daily board

Ataria is an optional part of Chintu that reads your sources (mail, calendar, work tools, news feeds, voice notes) on a schedule and builds a daily board: what needs you today, open todos, and a digest of what is worth knowing. The phone shows it behind the **✓** button when the selected computer has Ataria set up, and **Open the full dashboard** there (or **Open Ataria dashboard** in the tray) opens everything: the digest, Work, Finance, Kids, Growth, Home and past days.

Everything personal it needs (your name and timezone, personal life and work kept apart, which agent and model runs each job, who gets which digest) lives only in `config/ataria.json` in your Chintu folder, readable by you alone; the code and prompts in this repository contain none of it. Set it up, or change your answers later, with:

```sh
chintu-desktop ataria init      # about you, personal life, work, and which agent runs each job; re-run to edit
chintu-desktop ataria doctor    # checks the profile, vault, agent sign-ins and secret references
chintu-desktop ataria run notes # run one job now (or all of them, without a name), then rebuild the board
chintu-desktop ataria schedule  # what runs when, and how the last runs went
chintu-desktop ataria send --test NAME   # try WhatsApp or email delivery to one person
```

The installer never asks when a profile already exists: it runs `doctor` instead. To set up a new computer from a profile you already have, pass it to the installer (`… | bash -s -- --ataria-profile ~/ataria.json`); it is copied into place, readable by you alone, and no questions are asked. Otherwise it asks whether Ataria runs on this computer, on another one, or not yet. Ataria runs on one computer, and the others only show its dashboard; Chintu does not check this for you. On a computer that should not run it, choose "another computer" (or install with `--no-ataria-runtime`), then pair it with the one that does: `ssh that-computer chintu-desktop pairing-code | chintu-desktop ataria connect -`. Ataria's design is in [docs/13-ataria.md](docs/13-ataria.md); the schedule and sending digests by WhatsApp or email are both off until you switch them on. You can also answer the questions in a window: **Set up Ataria…** in the tray.

## Troubleshooting

**Ubuntu install fails with `cffi-… is not a supported wheel on this platform`.**
Packages older than 0.4.1 carried wheels for Python 3.12 only, and Ubuntu 26.04 has Python 3.14. Install 0.4.1 or later: rerun the one-liner.

**`sudo: A terminal is required to authenticate`.**
The installer ran without a terminal (for example through a tool or a non-interactive `ssh`). Run it in a terminal on the computer, or with `ssh -t`.

**The tray says the gateway port is in use by another program.**
Something else listens on 8765 (in testing, a Docker MCP server). Since 0.4.2 Chintu moves to the next free port in 8766-8799 automatically and saves it in `state/desktop.json` in the Chintu folder. Delete that file to go back to 8765. `chintu-desktop status` reports the port in use; `--port` forces one.

**Enable Tailscale Serve fails with "access denied" on Linux.**
Your user is not the Tailscale operator. Run `sudo tailscale set --operator=$USER` once, then choose **Enable Tailscale Serve…** again. The tray and the installer print the same command.

**Tailscale is not installed, signed out or stopped.**
The tray shows which. Install it from [tailscale.com](https://tailscale.com/download), then run `sudo tailscale up` (Linux) or open the Tailscale app and sign in (Mac). The phone and the computer must be on the same tailnet, with MagicDNS and HTTPS certificates enabled.

**The phone says "\<Computer\> is saved but not paired yet".**
The one-time code expired (after 10 minutes) or was already used. On the computer choose **Show pairing QR** (or **Refresh**). On the phone open the computer selector, tap **Edit name, voice aliases & pairing** under that computer, then **Scan the QR code shown by the computer**.

**The agent says it can't write or change files.**
The `inspect` profile is read-only by design. Switch to `develop` in Settings, see [permission profiles](#permission-profiles).

**The phone shows "Refused by the inspect profile: …" while the task still finishes.**
The agent tried something outside the profile, such as a path outside the workspace, and the guard blocked that one step. Switch profiles only if you really want to allow it.

<a id="tray-icon-missing-on-gnome"></a>
**The tray icon is missing on GNOME.**
Enable "AppIndicator and KStatusNotifierItem Support": `sudo apt install gnome-shell-extension-appindicator`, then log out and back in.

**macOS says the app can't be opened or is damaged.**
The app is not notarized. Use the one-liner (it clears the quarantine flag), run `xattr -dr com.apple.quarantine /Applications/Chintu.app`, or open it with right-click, **Open**. There is no published build for Intel Macs; build one with `scripts/package/build-dmg.sh` on an Intel Mac.

**Android says "App not installed" or reports a package conflict.**
An older build signed with a different key (for example a debug build) is installed. Uninstall it once, then install the release APK. Pairings stored on the phone are lost, so pair each computer again.

**An instruction is cut off before you finish speaking.**
Fixed in 0.5.0 on Android 13 and later: Chintu reads the microphone itself and ends an instruction after about two seconds of quiet. Update the app. On Android 12 the recogniser still ends on a short pause; speak continuously or turn off automatic sending to review the transcript.

**Saying "Chintu" does nothing.**
Check that **Wake word** is on in Settings and the "Chintu is listening for its name" notification is showing. After an app update or a phone restart, open Chintu once: Android does not let the listener start the microphone on its own. Allow **battery: unrestricted** for Chintu so Android does not stop it, and wait for the chime before speaking. It is also ignored while Chintu is listening or speaking.

**Chintu wakes up when nobody called it.**
Ordinary speech does not wake it in testing, but the phrase "chin two" or "chin to" can, because that is how the on-device model spells the wake word. Turn the wake word off with the notification's **Turn off** when that is a problem.

**Chintu opens with a "Chintu heard you" notification instead of the app.**
"Display over other apps" is not allowed for Chintu. Allow it in Android settings → Apps → Chintu, or tap the notification to talk.

**Where are the logs and files?**

| System | Chintu folder |
| --- | --- |
| New installs, Mac and Linux | `~/chintu/`, or the folder you chose in setup |
| Installed before 0.7.0-rc2, Ubuntu / Debian | `~/.local/share/chintu/` |
| Installed before 0.7.0-rc2, macOS | `~/Library/Application Support/Chintu/` |

It is the one folder for everything Chintu keeps, Ataria included:

```
~/chintu/
  config/        what you choose: chintu.json (folders, permissions, vault, services to watch), ataria.json
  data/          what must not be lost: chintu.sqlite3 (phones, chats, tasks, notes), ataria/ (run reports, sent messages)
  state/         desktop.json, the port in use; safe to delete while Chintu is stopped
  secrets/       keys and tokens
  services/      one file for each program that runs for Chintu
  logs/
  vaults/main/   your Markdown vault; voice notes are in 00-Inbox/Notes
  work/          the folder the agent starts with
```

Back up `config/`, `data/`, `secrets/` and `vaults/` with Chintu stopped, and keep the copy private. The agent can open only `vaults/` (your notes) and `work/` here. A folder of an earlier release is put in this order when Chintu next starts; the settings as they were stay in `data/before-layout/`.

**What is running?** `chintu-desktop services` lists it, and `services/` holds the same as JSON: status, process, port, log and last error. To see other programs there too, such as a vault syncer or the WhatsApp bridge, name them in `config/chintu.json`. Chintu only reports on those:

```json
"services": [
  {"name": "vault-sync", "title": "Vault syncer", "systemd": "vault-pull.timer"},
  {"name": "whatsapp", "title": "WhatsApp bridge", "port": 8790}
]
```

Use `systemd` for a user unit on Linux, `launchd` for a label on a Mac, or only `port`.

The tray's **Open daemon log** and **Open Chintu folder** open them, and `chintu-desktop status` prints a JSON snapshot of the gateway, Tailscale and Serve state.

## Uninstall

**Ubuntu / Debian**

```sh
chintu-desktop uninstall-autostart
chintu-desktop uninstall-service   # only if Chintu ran in the background
sudo apt purge chintu-desktop
tailscale serve reset          # only if you enabled Serve
```

Your Chintu folder stays. Deleting it also deletes **your vault and voice notes** when they are inside it, so move `vaults/` out first if you want to keep them.

**Mac**

1. Quit Chintu from the menu bar.
2. If you installed the login item: `/Applications/Chintu.app/Contents/MacOS/chintu-desktop uninstall-autostart`.
3. Delete `/Applications/Chintu.app`, Your Chintu folder stays; deleting it also deletes the vault and voice notes inside it.
4. If you enabled Serve: `tailscale serve reset` (with the Tailscale CLI, for example `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve reset`).

**Phone**

Uninstall the app. Then, on each computer you no longer want to reach from that phone, revoke it from the tray: **Paired phones ▸ Revoke \<name\>…**, then confirm. Without a desktop: `chintu-desktop gateway revoke --client-id <id>`, with the id from `chintu-desktop status`.

## Security and privacy

- The phone talks to a computer only over your tailnet through Tailscale Serve; the gateway binds to loopback and is never exposed to the internet.
- The tray and local pages prove themselves to the gateway with a secret that is regenerated on every gateway start.
- Each phone gets its own token, which expires after 30 days without use (you can change that), and revocation from the tray. Pairing the same phone again keeps its chats and notes. Tasks are isolated per phone.
- Result notifications are private on the lock screen.
- `inspect` and `develop` are confined to the workspace by a hook that checks every tool call and, for commands, the operating system's sandbox.

Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## For developers

| Path | What lives there |
| --- | --- |
| [`apps/android/`](apps/android/README.md) | Kotlin app (API 31+): speech, audio routing, pairing, activity and note modes |
| [`apps/desktop/`](apps/desktop/README.md) | Python tray app for macOS and GNOME: presence, QR pairing, gateway supervision, Tailscale Serve, revocation |
| [`services/gateway/`](services/gateway/README.md) | FastAPI gateway on loopback with SQLite task store, pairing, local-proof endpoints and voice notes |
| [`packages/agent-adapters/`](packages/agent-adapters/README.md) | Claude Agent SDK adapter, execution-profile confinement and the scripted fixture |
| [`contracts/`](contracts/) | OpenAPI 3.1 contract, adapter protocol and wire examples |
| `tests/` | Integration tests across gateway and adapters |
| `packaging/`, `scripts/package/` | APK, macOS app bundle and Debian package builds |
| [`deploy/`](deploy/README.md), `config/` | launchd and systemd units, example operator configuration |
| [`docs/`](docs/) | Numbered design documents, validation records and release notes |

Build and test (Python 3.12, `uv`, and a JDK 17 or 21 for the Android core checks):

```sh
make bootstrap                                          # uv venv + hash-pinned requirements-dev.lock
make PYTHON=.venv/bin/python test demo                  # contract, gateway, adapters, integration, Android core logic
.venv/bin/python -m unittest discover -s apps/desktop/tests
python3 apps/android/tools/android.py build :app:assembleDebug :app:lintDebug
```

The Android helper fetches Gradle and the SDK into `apps/android/.tooling/`; see [the Android README](apps/android/README.md). CI ([verify.yml](.github/workflows/verify.yml)) runs the Python suites and the Android build on every push and pull request.

- **Contract first.** Every HTTP route must exist in [`contracts/openapi.json`](contracts/openapi.json) before it is implemented; the gateway validates payloads against it and [`scripts/check_contract.py`](scripts/check_contract.py) checks it in CI. See the [API guide](docs/08-api-contract.md) and the [adapter protocol](contracts/adapter-protocol.md).
- **Packaging and releases.** The root `VERSION` file is the single version; tagging `v<version>` builds and publishes the APK, disk image and Debian packages. See [packaging and releases](docs/11-packaging-and-releases.md).
- **Design documents.** [Requirements](docs/01-requirements.md), [architecture](docs/02-architecture.md), [voice and Android](docs/03-voice-and-android.md), [agents and contracts](docs/04-agents-and-contracts.md), [security and operations](docs/05-security-and-operations.md), [delivery plan](docs/06-delivery-plan.md), [decisions and sources](docs/07-decisions-and-sources.md), [setup and first demo](docs/09-setup-and-first-demo.md), [the Chintu experience](docs/10-chintu-experience.md), [OKF data layer](docs/12-okf-notes.md), [Ataria plan](docs/13-ataria.md), [screen control plan](docs/14-screen-control.md), [the board](docs/15-board.md). Contributor conventions are in [AGENTS.md](AGENTS.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 Mohit Srivastava.
