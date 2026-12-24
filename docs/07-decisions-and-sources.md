# Decisions, questions, and sources

Design v0.2 · 10 October 2026

## Decision status

“Confirmed” means explicitly provided by the owner. “Proposed” is the design recommendation. A proposed decision is not an implementation approval. Revisit a choice when a compatibility result contradicts it; record the reason rather than editing assumptions silently.

| ID | Decision | Status | Rationale and consequence |
| --- | --- | --- | --- |
| D1 | Ubuntu executes desktop tasks | Confirmed | Local files and tools remain on the designated computer |
| D2 | Phone-to-desktop connectivity uses Tailscale | Confirmed | No custom public ingress is required |
| D3 | Project home is `~/dev/continuum/chintu` | Confirmed | All design files and future project-owned assets have one home |
| D4 | Design precedes implementation; parallel implementation now authorized | Confirmed | Owner requested phase agents on 10 October 2026; device/accounts and deployment remain explicit |
| D5 | Use a native Android companion | Confirmed design direction | Owner accepted the Android speech and text transport design |
| D6 | Separate voice sessions from durable jobs | Proposed | Conversation and mobile connection can end without cancelling work |
| D7 | Start with push-to-talk, then wake word/full duplex | Proposed | Resolve real audio-route behavior before continuous listening |
| D8 | Use local programmatic Claude/Codex sessions | Proposed | Supported integration boundary; existing app-chat handoff stays an explicit question |
| D9 | Use Python/FastAPI, SQLite, and a user service | Proposed | Small operational footprint for one owner and host |
| D10 | Android handles speech; Ubuntu receives and returns text/task data | Confirmed design direction | Replaces the earlier audio-relay proposal; no OpenAI speech APIs; Android offline capabilities need device validation |
| D11 | One active task by default, then a bounded queue | Proposed | Reduces workspace conflicts; separate worktrees can support later concurrency |
| D12 | Use task-scoped grants and precise additional approvals | Proposed | Autonomous authorized work with explicit boundaries on new permissions |
| D13 | Pair the app in addition to private network access | Proposed | Independent client identity and revocation |
| D14 | Keep raw audio transient by default | Proposed | Task history is useful without indefinite recordings |
| D15 | Treat restart uncertainty as interrupted work | Proposed | Prevent duplicate side effects from automatic resubmission |
| D16 | Chintu is a calm, concise companion with an animated presence | Confirmed | Owner requested a name, persona, and open-app speaking UX; text and destination remain visible |
| D17 | Select among named Ubuntu/Mac computers on Tailscale using UI or Chintu voice commands | Confirmed | Pair each host independently; only confirm after authenticated access succeeds; aliases must resolve uniquely |
| D18 | Audio source and execution destination are independent | Confirmed | Owner clarified Bluetooth supplies speech while computer selection routes text; no headset falls back to phone speaker/microphone |
| D19 | Offer explicit foreground hands-free and separate automatic-send controls | Implemented scope | Open-app conversation uses bounded speech turns, not a screen-off wake engine; both controls stop on background; physical acceptance remains pending |
| D20 | Minimal purple-orb home and call-style audio selector | Confirmed | Owner supplied a visual reference and requested simpler UI; move forms/settings to sheets, automatically detect connected Bluetooth and otherwise use phone audio |
| D45 | With Full access on, the gateway adds a `home-folder` workspace for the owner's home folder, offered with the `desktop` profile only, and the phone's New chat page switches workspace | Implemented | Full access already lets the agent work anywhere, but the folder picker only browsed registered workspaces, so a chat could not start in a project outside them. The workspace is added only when the claude-agent runtime and at least one workspace list `desktop`, and never when a workspace already is the home folder; `inspect` and `develop` never see it, so confinement is unchanged |
| D46 | The agent controls the phone app only by suggesting actions in the task result; the phone holds the allow-list | Implemented; device check pending | Issue #19. A compromised or confused agent can at most ask: more permissions need the owner's yes on the phone, and unknown actions are ignored |
| D44 | Run agent work outside conversations from cards on a board: one label per card, explicit assignment to an agent, recurring templates, and one decision mechanism that no timeout ever approves | Confirmed; phase 1 in progress | The owner wants agents to work on their own and come back for decisions, from the phone, for code review, research, replies, approvals and coding squads (21 Dec 2026). "No card, no work" keeps every agent action visible, assignable and stoppable. The board lives in the gateway, because cards run as ordinary tasks with the same queue, adapters and confinement. It is off by default, and labels are code while their contents are configuration. Five phases, the order the owner confirmed: [15-board.md](15-board.md) |
| D43 | Open the phone's chats, settings and forms as screens of their own, with back navigation, instead of sheets over the home screen; list chats like a messaging app | Implemented; AGENTS.md updated | The owner found the overlays heavy and asked for one page at a time, with ‹ or a slide back, and for chats as in WhatsApp (21 Dec 2026). Pages are part of the activity's window, so they also get the keyboard's insets, which Android 15 dialogs did not, and the message box was hidden behind the keyboard. Short questions stay bottom sheets |
| D42 | Run Chintu without a desktop as a systemd user service, `chintu-desktop background`, that reuses the tray's code; pair from a terminal | Implemented | The owner cannot log in to the desktop of their Linux computer, and the tray needs one, so nothing ran there (21 Dec 2026). The service runs the same supervision as the tray, so the two cannot drift apart, and adds restarts of a program that stops (5 s to 5 min apart). Lingering starts it at boot. Tailscale Serve is turned on only when the owner chose it at install (`--tailscale-serve`), the same consent the tray asks for. Linux only: a Mac always has its menu bar |
| D41 | Try a failed or interrupted Ataria run again, and run missed morning jobs with midday | Implemented | One bad moment used to cost the day's board, and morning-only jobs were lost when the computer slept until midday. Jobs only read their sources and write their own folders, and messages are recorded before sending, so a repeat is safe. At most three tries, twenty minutes or more apart, and only the jobs that did not succeed with those that build on them |
| D40 | Keep what the owner edits in a voice note's file | Implemented; amends D32 | Chintu rewrote the file from its own copy, so corrections and tags made in Obsidian were lost when a note was continued. An edited file now keeps its text, title and extra frontmatter, and only new phrases are added below |
| D39 | Keep everything in one folder, `~/chintu` on every system, with one vault inside it that Chintu and Ataria share; no separate `notes/` | Implemented; amends D33 | The owner asked why the vault sat outside the Chintu folder, why notes had a folder of their own, and to treat Chintu and Ataria as a single application. They then asked for separate folders by kind (`config/`, `data/`, `state/`, `services/`), so keys got `secrets/` and each folder has one rule for backup and for the agent. `services/` shows what runs, including programs the owner names. The vault is named once, as `vault` in `config/chintu.json`; `DATA_HOME` is only a fallback for older settings. A visible folder lets Obsidian open the vault. Folders and vaults already in use stay where they are. Cost: deleting the Chintu folder deletes the vault too, which the uninstall guide says |
| D38 | Split Ataria's `personal` job: private mail without the web, and a `news` job with the web that sees nothing private | Implemented | One job read mail extracts and searched the web, so a hostile mail could have had private words sent out in a search. Only the prompt forbade it. The runner now refuses web search to a job that could see anything private, and gives it only to Claude, because Codex's sandbox can read any file |
| D37 | Run `develop` commands in Claude Code's operating-system sandbox, close protected places in `inspect` and `develop`, and start new installs in a folder of their own | Implemented; extends D21 | The text filter was not a boundary: a script could read SSH keys, change startup files or upload files. No sandbox means no commands. Project `.claude` settings are no longer loaded for `develop`, as they could open the sandbox. Cost: signed commits, pushes and unlisted downloads need Full access |
| D36 | Renew a phone's credential while it is used, and keep its identity when it pairs again | Implemented | Pairing ended 30 days after the scan however much the phone was used, and pairing again hid every chat and note. The old credential only proves which phone it is; a fresh code from the computer is still needed. A reinstalled app has no old credential and starts empty |
| D35 | Let the owner clear an interrupted task from the phone or the tray | Implemented; amends the offline-only reconciliation | A restart in the middle of a task closed its folder, and every folder around it, until a command was run with the gateway stopped. The owner still has to look first, and the task is never run again by itself |
| D34 | Control a paired computer's screen, mouse and keyboard by voice from the phone, with a planner and a fast decision model on each machine's daemon | Proposed | Owner asked for Skydive-like control of remote systems and for a decision model on each daemon (18 Dec 2026). Built in Chintu, with Freefall as a reference only; a separate profile turned on at the computer, and risky steps approved on the unlocked phone. Plan: [14-screen-control.md](14-screen-control.md) |
| D33 | Give the Chintu folder a fixed layout under `CHINTU_HOME`: `gateway.local.json` and `desktop.json` at the top, `data/` (database, secret), `logs/` and `notes/` | Implemented | Owner asked for a proper folder structure and a `CHINTU_HOME` that can be anywhere (17 Dec 2026). Every entry point honours it, the gateway CLI included; a flat folder from an earlier release moves into the layout once, keeping a config backup; a checkout's own `var/` stays flat |
| D32 | A voice note is a session: its OKF file is rewritten after every phrase with `state: open` or `finished`, can be reopened ("Continued" heading), titled, listed and moved to the system Trash; the phone may choose the notes folder inside the owner's home | Implemented; amends D22's "written once" | A note that only appears when finished is lost when the phone or the network fails mid-dictation, and the owner asked to continue and delete notes. The folder chosen from the phone is kept in the gateway database, cannot leave the home folder and is named to the agent on every task; new installs default to `CHINTU_HOME/notes` |
| D31 | Turn the `desktop` (Full access) profile on or off per computer from the tray or `chintu-desktop full-access`, never from the phone | Implemented | The owner wants Full access available without editing JSON, but a phone that can grant itself more authority defeats task-scoped authorisation. The switch rewrites `gateway.local.json` atomically and restarts the gateway the tray started, after any running tasks finish so none is interrupted; the phone offers Full access, with a warning, only when the computer lists it |
| D30 | Fork a saved Claude Code or Codex session into a new chat instead of resuming it | Implemented | Owner asked to continue work started at the terminal. Resuming the original would let two writers share one session; a fork (`fork_session` in the Agent SDK, `codex exec fork`) copies it and leaves the terminal's session untouched. Only sessions saved for the chat's folder are offered, and only for the agent the chat uses |
| D29 | Ask "continue or start new?" when Chintu opens after ten quiet minutes, and hold a message sent two hours after the chat's last activity until the owner answers | Implemented | A voice turn after a long gap usually starts new work; resuming silently mixes unrelated context into a session. The question is spoken and tappable; anything else said first counts as continuing |
| D28 | When a chat's agent session cannot be resumed, refuse the turn with `409 session_unavailable` and let the owner choose a recap or a fresh start | Implemented | Silently starting a new session loses context without saying so. Reasons: the last turn was interrupted, no session was ever saved, or the saved session file is gone. A recap prefixes up to 6,000 characters of the chat's recent turns to the new session's first prompt; the stored turn keeps the owner's words |
| D27 | Tag conversations and filter the Chats list by tag | Implemented | Owner asked for grouping across many chats. Tags are lowercase labels (up to ten per chat), set when a chat starts, from the chat header or by "Chintu, tag this NAME" |
| D26 | Pin a model to each conversation, chosen when it starts | Implemented | A session cannot change model midway without confusing its context. The `claude-agent` runtime lists allowed models in the operator config, the first being the default; the CLI runtimes take none. "Chintu, new chat with sonnet" picks by family |
| D25 | Bring Ataria, the owner's scheduled automations, into this repository as an optional public component: one phone app, one desktop app supervising two daemons | Confirmed | Owner wants others to install and run their own copy, on macOS as well as Linux, without system-specific setup (22 Nov 2026). The phone app gains an Ataria tab. The desktop app supervises the unchanged Chintu gateway and a separate Ataria engine (scheduler, jobs, merge, API), and the gateway passes phone requests to the engine on loopback, so pairing stays single. The repository ships opinionated flows, prompts, skills and profiles, but no credentials or personal information: anything about a person comes from `ataria.json`, created at install. Supersedes the separate-repositories part of D22; the shared OKF data layer stands. Plan: [13-ataria.md](13-ataria.md) |
| D24 | Push events with server-sent events, keep polling as the fallback | Implemented | Owner asked for streaming chat that is scalable, highly available and robust. SSE fits one-way computer-to-phone traffic, works over the existing Tailscale HTTPS and bearer token, resumes with `Last-Event-ID`, and needs no Android library; WebSocket was rejected as two-way machinery the API does not need. Durable events and the polling cursor stay the source of truth, so a dropped stream, a restart or an older gateway only falls back to polling |
| D23 | Make the conversation the shared base for voice and chat | Implemented | Owner asked for preserved session context across voice turns, a WhatsApp-like chat with the same sessions, a new-session button, a tool list and a per-session working directory. A conversation pins project, provider, profile and a working directory inside the workspace, and each turn resumes its provider session; the folder is fixed because Claude Code keys sessions by working directory; folders outside registered workspaces stay out of reach |
| D22 | Write user data as OKF v0.2 files shared with the owner's other automations; keep those projects in separate repositories | Confirmed; repositories part superseded by D25 | Owner chose separate repositories with one common data layer (18 Nov 2026). Voice notes become `type: Chintu Note` files in an OKF bundle (`docs/12-okf-notes.md`); operational state stays in SQLite; readers accept older notes without frontmatter |
| D21 | Add a Claude Agent SDK execution provider (`claude-agent`) beside the restricted CLI adapters | Confirmed | Owner requested tasks that work like Claude Code/Claude Desktop: full built-in tools, the host's MCP servers, same-session follow-ups, and interrupt cancellation. Enabled by explicit config plus a profile list rather than CLI protocol evidence; `desktop` (`bypassPermissions`) is opt-in per runtime and project; no API key is passed and the owner's own CLI login is reused, so entitlement/billing stays Q4; cloud connectors from claude.ai/Claude Desktop remain unreachable |

On 10 October 2026, the owner excluded OpenAI text-to-speech, requested Android speech recognition with text sent to Ubuntu, and accepted the resulting data-flow diagram. D10 records that direction. The owner subsequently requested parallel phase agents with an API contract first. [08-api-contract.md](08-api-contract.md) provides the implementation baseline. Real provider billing, device capability, and existing-chat compatibility questions remain unresolved until explicitly configured and tested.

## Open questions

| ID | Decision needed | Proposed assumption until resolved | Needed by |
| --- | --- | --- | --- |
| Q1 | Google Pixel 9 Pro confirmed by owner; installed Android version, Bluetooth microphone, and offline speech engines/languages still need checking | Prefer on-device recognition and offline TTS; measure actual routing and retain typing if unavailable; see [target setup](validation/m0-target-setup.md) | M0 inventory / M1 speech validation |
| Q2 | Is screen-off wake-word listening eventually required? | Owner requested the open-app agent UX; foreground hands-free is explicit, dedicated background wake word remains V2 | M8 |
| Q3 | Does “Claude Desktop or GPT itself” require continuing an existing app chat, or are dedicated Chintu agent sessions acceptable? | Dedicated local agent sessions | Before choosing adapters |
| Q4 | Reuse supported agent CLI subscriptions, allow agent API billing, or both? What is the agent budget? | No entitlement or budget assumed; OpenAI speech APIs excluded; Android network speech is a separate explicit choice | M0 / M3 agent validation |
| Q5 | Which Ubuntu release/hardware, first project, and first useful task should be supported? | One registered project and read-only repository investigation first | M0 / M3 |
| Q6 | Can Ubuntu stay awake while away, and should service operation continue after logout/reboot? | Availability is explicit; no automatic power-policy change | M0 / M7 |
| Q7 | English only or Hindi/Hinglish too? | English test baseline; verify each selected recognition/TTS language | M1 |
| Q8 | Are reliable notifications needed when the phone app is suspended or offline? | Results retained for reconnect; no push-delivery guarantee | Before adding push infrastructure |
| Q9 | Which future tools are actually needed: repository work, browser, email, calendar, general desktop apps? | Repository/file tasks first; other tools individually scoped | After V1 workflow selection |
| Q10 | How restrictive should execution isolation be, and which project actions can be pre-authorized? | Tested restricted profile; broader grants explicit | M3 before real agent tasks; M6 for edits |
| Q11 | May screenshots be sent to OpenAI for the screen-control decision model? | Trial on a test app only, then choose from the results | Before D34 step S1 |
| Q12 | Must sending, deleting, paying and entering credentials always need a phone tap? | Yes, with no off switch at first | Before D34 step S2 |
| Q13 | Which machine gets screen control first? | The Mac; Ubuntu afterwards | Before D34 step S1 |

Q1, Q3, Q4, and Q5 have the greatest architectural impact. The documentation can be reviewed while they are unanswered; implementation must not silently resolve account or permission choices.

## Alternatives considered

| Alternative | Assessment |
| --- | --- |
| Existing Claude Remote Control | Useful standalone path for continuing local Claude Code work from mobile, but its vendor connection does not supply the complete custom Tailscale and multi-provider voice design |
| Automating Claude Desktop/ChatGPT windows | Requires fragile application-specific UI behavior and may not preserve supported session semantics; choose only if exact desktop-chat reuse is a confirmed requirement and supported access is available |
| Phone browser/PWA as the primary client | Useful for a foreground prototype; background microphone and device-routing requirements favor a native app for the intended experience |
| Cloud speech with an Ubuntu relay or direct WebRTC | Superseded by accepted Android speech/text transport design; not part of V1 |
| Fully local speech and agent inference | Android on-device speech is preferred where supported; local agent models remain a separate hardware/capability decision |
| Multiple workflow services or a distributed queue | No current single-user scale requirement; begin with a durable local task manager |

## Official source ledger

The initial source ledger was checked on 8 October 2026. Android speech references S14–S16 were checked during the 10 October 2026 design revision, and S17–S18 while implementing D21. They support capability statements, not a claim that the proposed system has been implemented or tested. Recheck provider behavior against the exact versions selected during M3.

| ID | Official source | Relevant evidence |
| --- | --- | --- |
| S1 | [Android foreground service types](https://developer.android.com/develop/background-work/services/fgs/service-types) | Microphone service permissions and background-start restrictions |
| S2 | [Android Audio Manager communication-device guide](https://developer.android.com/develop/connectivity/bluetooth/ble-audio/audio-manager) | Communication-device selection and callbacks for compatible Bluetooth audio |
| S3 | [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) | Private tailnet service access, HTTPS, access rules, and identity-header considerations |
| S4 | [OpenAI Realtime API](https://developers.openai.com/api/docs/guides/realtime) | Historical source for superseded cloud voice proposal; excluded from V1 |
| S5 | [Run Claude Code programmatically](https://code.claude.com/docs/en/headless) | CLI-based programmatic execution, structured output, continuation, and configuration behavior |
| S6 | [Claude Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview) | Agent loop integration, supported SDKs, and authentication guidance |
| S7 | [Claude Agent SDK permissions](https://code.claude.com/docs/en/agent-sdk/permissions) | Permission modes/rules and runtime approval callbacks |
| S8 | [Codex App Server](https://learn.chatgpt.com/docs/app-server) | Local integration, session/event/approval contract, transport maturity, and authentication modes |
| S9 | [Codex SDK](https://learn.chatgpt.com/docs/codex-sdk) | Programmatic local agent control and session continuation |
| S10 | [Claude Code Remote Control](https://code.claude.com/docs/en/remote-control) | Mobile continuation of local work and the vendor-mediated network path |
| S11 | [Ubuntu loginctl manpage](https://manpages.ubuntu.com/manpages/noble/man1/loginctl.1.html) | User-manager lifetime and lingering behavior; actual host configuration still requires verification |
| S12 | [SQLite online backup](https://sqlite.org/backup.html) | Consistent database-backup approach |
| S13 | [Bluetooth Advanced Audio Distribution Profile](https://www.bluetooth.com/specifications/specs/advanced-audio-distribution-profile-1-4/) | Media audio profile reference; device microphone support remains hardware-specific |
| S14 | [Android SpeechRecognizer](https://developer.android.com/reference/android/speech/SpeechRecognizer) | Bounded speech recognition, on-device availability from API 31, and continuous-recognition limitations |
| S15 | [Android TextToSpeech](https://developer.android.com/reference/android/speech/tts/TextToSpeech) | Speech synthesis, voice/language selection, playback queues, and stop behavior |
| S16 | [Android RecognizerIntent](https://developer.android.com/reference/android/speech/RecognizerIntent) | Recognition configuration; offline preference may be ignored by an engine |
| S17 | [Claude Agent SDK Python reference](https://code.claude.com/docs/en/agent-sdk/python) | `ClaudeSDKClient` connect/query/receive_response/interrupt, `ClaudeAgentOptions` (`cwd`, `resume`, `permission_mode`, `tools`, `allowed_tools`, `setting_sources`, `model`, `cli_path`), message types; checked 10 October 2026 against package 0.2.165 |
| S18 | [Claude Agent SDK sessions](https://code.claude.com/docs/en/agent-sdk/sessions) | Session ID in `ResultMessage.session_id`/init `SystemMessage.data`; `resume` semantics and same-machine session files |

## Assumptions explicitly not made

- A Bluetooth speaker necessarily has a usable microphone.
- A normal mobile browser will remain a dependable always-listening background client.
- Tailscale makes provider inference or provider-retained data local.
- Using Android speech APIs guarantees offline recognition or synthesis on every phone and language.
- A ChatGPT or Claude chat subscription automatically pays for a custom voice API or every agent SDK integration.
- Local CLI sessions automatically inherit existing desktop-app conversations.
- Setting an agent's working directory confines its filesystem access.
- A saved task record guarantees that a worker survives Ubuntu reboot.
- Idempotent task submission provides exactly-once semantics for arbitrary external actions.
- Killing a process reverses actions it already completed.
- An offline or suspended phone will receive a completion alert without an additional delivery mechanism.

## Next design review

Record the M0 device/account inventory while authorized implementation proceeds against the shared contract. Validate Android speech in M1 and local agent capabilities in M3. Follow the independently testable phases in [06-delivery-plan.md](06-delivery-plan.md). Material scope changes must update requirement IDs and the validation matrix; fixture passes do not replace real-device/provider acceptance evidence.
