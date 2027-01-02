# Using Chintu

[Talking](#talking) · [Chats](#chats) · [Chats and your terminal](#chats-and-your-terminal) · [Notes](#notes) · [Other agents and the board](#other-agents-and-the-board) · [Wake word](#wake-word-chintu) · [Screen control](#screen-control-ubuntu-and-mac-off-by-default) · [Permission profiles](#permission-profiles) · [Ataria](#ataria-daily-board)

This guide describes the Android app. The [web app](16-iphone-and-ipad.md) for iPhone, iPad and browsers has most of it, without the wake word.

## Talking

- Tap the mic and speak. Chintu sends the final transcript to the selected computer and speaks the reply. The orb shows what is happening: listening, thinking (while the computer works) and speaking.
- **Stop speaking** stops the audio only. The task on the computer keeps running.
- **Automatic sending** is on by default. Turn it off in System settings to review each transcript before it is sent.
- **Quiet mode** (System settings) mutes spoken output and queues instructions; read the results in the chat, or in **System settings → Activity log**.
- **Hands-free while the app is open** (System settings) keeps listening between turns while Chintu is in the foreground.

## Chats

- **Chats remember.** Everything you say or type joins the current chat, and the agent keeps the context of that chat: follow-ups like "and the one before?" work. Tap **💬** beside the mic for your chats, listed like a messaging app with the newest first, and tap one to open it (hold 💬, or the mic, for the current chat). **‹** or the back gesture returns to the list and then to the home screen. In a chat, **🔊** mutes spoken replies (**🔇**) until you tap it again. Inside a chat you see the thread: every step the agent takes and its full reply stream in as it works. Type there, stop a running request, or tap a reply to hear it again.
- **New chat** (＋ at the top of the chat list or in a chat, or say "Chintu, new chat") starts a fresh session. Pick the folder the agent works in, the permission, the model and tags; say "Chintu, new chat in Downloads with sonnet" to choose by voice. **Continue a saved session** starts the chat from a copy of a Claude Code or Codex session saved in that folder. **Chats** lists earlier conversations on that computer and filters them by tag ("Chintu, tag this release", or **#** in the chat), and **Tools** shows the tools, MCP servers and skills the agent can use in the current chat.
- **Resuming safely.** After a quiet spell Chintu asks whether to continue the current chat or start a new one, and if the computer can't resume a chat's session it asks whether to start again with a recap of the chat or fresh. Answer by voice or with the buttons.

## Chats and your terminal

- **Continue from a terminal.** Run `chintu-desktop control --install` once. Then type `/chintu-control` in a Claude Code session and close it with `/exit`; on the phone, start a new chat in the same folder and choose it under **Continue a saved session**. Take it back with `claude --resume <id>`. It works for sessions of the default `~/.claude` profile. In Codex, type `!chintu-desktop control` instead.
- **Open a phone chat in a terminal.** Run `chintu-desktop resume` on that computer and pick a chat, or name it: `chintu-desktop resume 2`, `chintu-desktop resume migration`. In Claude Code, `/chintu-resume` lists the same chats and `/chintu-resume 2` gives you the `/resume` line to type (`chintu-desktop control --install` adds it; run it again if you installed `/chintu-control` before). The phone waits until you `/exit`, then goes on with everything said in the terminal; its own thread shows only the phone's turns. `--copy` opens a copy instead, and the phone can go on at once. Codex chats open in Codex, from a plain terminal.

## Notes

- **Notes** (✎ on the home screen, or "Chintu, new note called standup") dictate into a Markdown file on the computer, updated after every phrase. Say "finish note", or just "Chintu", or tap ✎ or the banner to save. Hold ✎ for your notes: tap one to continue it ("Chintu, continue note standup" also works) or hold it to move its file to the computer's Trash. Notes go to `00-Inbox/Notes` in your vault; change the folder from the notes list.

## Other agents and the board

- **Ask several agents at once.** An *Ask a squad* card asks up to four agents, also on another computer (`chintu-desktop helper add Mac`), and merges their answers; see [the board](15-board.md#squads).
- **Get draft pull requests.** `chintu-desktop github on` lets accepted code cards open them with this computer's `gh` sign-in; see [the board](15-board.md#coding-cards-phase-3-first-part).
- **Use Codex as well as Claude.** Install Codex, sign in with `codex login`, then run `chintu-desktop codex on` on that computer and restart Chintu. It first tests, with programs and not with promises, that Codex cannot write outside its folder, read your keys and sign-ins, or use the network; only then is it switched on. New chat then offers **Codex** as the agent, and coding cards have it review what Claude wrote. Codex gets no web search, connected accounts or Full access here. After a Codex update, run the command again. `--models a,b` offers a choice of models.
- **Let Grok join squads (Linux).** Install Grok and bubblewrap, sign in with `grok login`, run `chintu-desktop grok on` and restart Chintu. It first checks that Grok sees only one folder and cannot write in it. Grok then answers **Ask a squad** cards; it does not hold chats or change files. After a Grok update, run the command again.

## Wake word: "Chintu"

Turn on **Settings → Conversation → Wake word** to talk without touching the phone, even with the screen off or the phone locked.

1. Allow what Chintu asks for: microphone, notifications, **battery: unrestricted** (so Android does not stop the listener) and **Display over other apps** (so Chintu can open itself from the background or over the lock screen; without it you get a tap-to-talk notification instead).
2. A permanent notification, "Chintu is listening for its name", shows the listener is on. Its **Turn off** button stops it; switch it back on in Settings.
3. Say **"Chintu"**, wait for the short chime, then give the instruction. Pauses mid-sentence are fine: Chintu sends the instruction after about two seconds of quiet.

The wake word is recognised on the phone (Vosk, offline); no audio leaves the phone until you speak an instruction after the chime. While Chintu is listening or speaking the wake word is ignored, so stop a reply with the button. Android shows its green microphone indicator while the listener is on.

<p>
  <img src="images/install/phone-6-instruction-accepted.png" width="240" alt="Home screen while a task runs: Cobra is working on it, Instruction accepted by Cobra">
  <img src="images/install/phone-7-reply.png" width="240" alt="Home screen while Chintu speaks the reply: Here's what I found, with the Stop speaking button">
</p>

## Screen control (Ubuntu and Mac, off by default)

`chintu-desktop screen on` lets a chat see the windows on this computer and press and fill what is in them. Sending, deleting, paying, settings and anything unclear waits for your tap in the Android app or the [web app](16-iphone-and-ipad.md). It refuses terminals, passwords, password managers and Chintu itself. The text of the windows it looks at goes to Claude; pictures of them only after `chintu-desktop screen on --pictures`. The Mac asks you to turn on Chintu under Privacy & Security, Accessibility; Ubuntu asks once whether chats may press keys. In such a chat, **Live** lets you keep talking while the computer works along; only text leaves the phone. See [screen control](14-screen-control.md) for what it can't do yet.

## Permission profiles

Each task runs under a permission profile that decides what the agent may do on the computer. The workspace is one of the folders you chose during setup; a new install starts with `work/` in the Chintu folder.

| Profile | What it can do | Available |
| --- | --- | --- |
| `inspect` (default) | Read and search files inside the workspace. Nothing is changed. | Always |
| `develop` | Also create and edit files and run commands, in a sandbox: changes stay in the workspace and the internet is closed except for domains you list. | Always |
| `desktop` (Full access) | Everything Claude Code can do on the whole computer, including connectors (mail, calendar, Slack), MCP servers and web search. | Only when allowed on that computer: **Allow Full access** in the tray, or `chintu-desktop full-access on` |

`inspect` and `develop` allow only file tools (and commands in `develop`), so connectors, MCP servers and web tools are refused there. Keys, sign-ins and Chintu's own files stay closed even inside the workspace. A hook checks every tool call and commands run in the system's sandbox; the exact guarantees and gaps are in [deploy/README.md](../deploy/README.md#execution-profiles), which also explains [how to enable `desktop`](../deploy/README.md#enabling-the-desktop-profile).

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

The installer never asks when a profile already exists: it runs `doctor` instead. To set up a new computer from a profile you already have, pass it to the installer (`… | bash -s -- --ataria-profile ~/ataria.json`); it is copied into place, readable by you alone, and no questions are asked. Otherwise it asks whether Ataria runs on this computer, on another one, or not yet. Ataria runs on one computer, and the others only show its dashboard; Chintu does not check this for you. On a computer that should not run it, choose "another computer" (or install with `--no-ataria-runtime`), then pair it with the one that does: `ssh that-computer chintu-desktop pairing-code | chintu-desktop ataria connect -`. Ataria's design is in [docs/13-ataria.md](13-ataria.md); the schedule and sending digests by WhatsApp or email are both off until you switch them on. You can also answer the questions in a window: **Set up Ataria…** in the tray.
