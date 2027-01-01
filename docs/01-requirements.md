# Product requirements

Design v0.3 · 10 October 2026 · Android redesign implemented; device acceptance pending

## Outcome

Chintu lets its owner talk through a phone-connected Bluetooth device, assign useful work to their Ubuntu computer, and receive spoken progress and results. The owner can choose Claude or GPT, continue a task, answer a question, and cancel work without sitting at the computer.

The product has one owner and one enrolled Android phone. The owner has now requested multiple named execution computers on Tailscale, including Ubuntu and Mac, with a persistent selection for subsequent instructions. Each computer needs its own gateway, pairing, and validated runtime; multi-user sharing remains out of scope.

## What is confirmed and what is proposed

| Item | Status | Consequence |
| --- | --- | --- |
| Ubuntu desktop | Confirmed | Target local agent runners and Linux process supervision |
| Phone-connected Bluetooth audio | Confirmed | Audio input route must be established from the actual device |
| Selectable audio devices with phone fallback | Confirmed | Prefer a compatible connected headset; use phone speaker/microphone without one |
| Multiple named computers and spoken destination switching | Confirmed | Saved per-host pairing; confirm reachability before switching; audio selection is independent |
| Animated Chintu persona while the app is open | Confirmed | Clearly distinguish listening, thinking, and speaking, with readable text |
| Tailscale connectivity | Confirmed | Expose the application only within the tailnet |
| Claude and GPT execution | Confirmed | Maintain separate adapters and task sessions |
| Design before coding | Confirmed | Design and the text-only API baseline precede parallel implementation |
| Project home `~/dev/continuum/chintu` | Confirmed | Keep project-owned deliverables together |
| Android native companion | Confirmed design direction | Handles speech recognition, speech playback, and task controls |
| Desktop agent runtimes rather than existing chat handoff | Proposed | Requires agreement on the interpretation of “Claude Desktop or GPT itself” |
| Push-to-talk before wake word | Proposed sequence | Establish a reliable audio and task path first |
| Android speech recognition and text-to-speech | Confirmed design direction | Exchange text and task data with Ubuntu; prefer supported on-device speech engines |
| OpenAI speech APIs | Excluded | No OpenAI transcription, text-to-speech, or Realtime dependency |
| English first | Proposed test baseline | Hindi/Hinglish support can be added to the acceptance corpus if wanted |

## User journeys

### Assign work while away

The user opens a listening session and says, “Ask Claude to explain the authentication module in my project.” Chintu resolves the registered project, submits a task, records it, and confirms the chosen worker. The user can end the conversation while the desktop keeps working. The result appears when the phone is next connected; live spoken delivery requires an active client connection and playback permission.

### Continue a specific task

The user asks, “What did the test investigation find?” The gateway maps the request to a visible task. If more than one task matches, it asks which one. A follow-up reaches the same agent session. “Use GPT for the next task” does not migrate the active Claude session.

### Respond to an agent question

The agent needs a product choice or an additional permission. Chintu distinguishes an ordinary clarification from an approval request. The user sees the task and relevant context. A permission decision is applied only to the identified request and permitted scope.

### Recover from connectivity loss

A cellular handover disconnects the phone. The desktop continues accepted jobs. After reconnection, the phone requests events after its last received event ID and displays the current state. If the original submit response was lost, retrying with the same idempotency key returns the original task.

### Interrupt or cancel

“Stop speaking” stops playback. “Cancel the test investigation” requests task cancellation. Cancellation reaches a confirmed terminal outcome, or Chintu reports that execution is still stopping or needs reconciliation. It does not imply completed external actions were undone.

## Functional requirements

| ID | Requirement | Release | Acceptance evidence |
| --- | --- | --- | --- |
| FR-01 | Convert a deliberate voice turn into text on Android | V1 | Recognized text is visible and reaches Ubuntu as a text instruction; speech-engine online/offline behavior is recorded |
| FR-02 | Play replies through the selected Bluetooth device | V1 | Playback verified on the user's actual device |
| FR-03 | Fall back to the phone microphone when no compatible Bluetooth input exists | V1 | App displays the actual active input route |
| FR-04 | Reach Ubuntu through Tailscale and authenticate the application client | V1 | Authorized phone connects; revoked client is rejected |
| FR-05 | Select a registered project and Claude or GPT for a task | V1 | Stored task records the project and immutable provider choice |
| FR-06 | Execute useful local file/code tasks with both providers | V1 | Each adapter completes a bounded real task on Ubuntu |
| FR-07 | Return task progress, output references, and a spoken final summary | V1 | UI and speech agree with durable task state |
| FR-08 | Preserve task and provider-session identity across phone reconnection | V1 | Same task survives network interruption without a second run |
| FR-09 | Continue, clarify, or cancel an existing task | V1 | Correct provider session receives the message or interrupt |
| FR-10 | Preserve required runtime approval requests and enforce their decisions | V1 | Allow, deny, expire, and revoke cases are verified per adapter |
| FR-11 | Distinguish voice interruption from execution cancellation | V1 | Both behaviors tested independently |
| FR-12 | Report unavailable desktop, provider, or audio routes accurately | V1 | Fault scenarios produce actionable states rather than success claims |
| FR-13 | Detect a local wake word during a user-enabled listening session | V2 | Measured false wakes, misses, and battery use on the target phone |
| FR-14 | Support full-duplex speech with echo control and barge-in | V2 | Device-specific acoustic tests pass |
| FR-15 | Review past tasks and deliberately resume supported agent sessions | V1 | Task history persists across application restart |
| FR-16 | List and select connected communication audio devices independently of the execution computer | V1 | Real headset switching, active-route confirmation and phone fallback pass on Pixel |
| FR-17 | Discover visible Tailscale computers and save per-host pairing and voice aliases | V1 | Discovery is authenticated; each host has isolated credentials, cursor, draft and pending request |
| FR-18 | Handle “Chintu, connect me to NAME” and “Chintu, switch to NAME” locally | V1 | Exact unique name/alias resolves; successful authenticated connection precedes spoken confirmation; failed/ambiguous switches preserve destination |
| FR-19 | Present Chintu as an animated conversational companion | V1 | Orb follows actual recognition/TTS lifecycle, text stays readable, and open-app hands-free pauses for playback/review and stops on background |
| FR-20 | Keep voice and chat turns in one conversation that resumes the same agent session until the owner starts a new one | V1 | Second turn resumes the first turn's provider session; “New chat” or “Chintu, new chat” starts a fresh session; voice and typed turns land in the same thread |
| FR-21 | Offer a chat view of conversations on each computer: list, open, continue, stop a running turn, archive | V1 | Chats list ordered by last activity; thread streams every tool step and the full reply text while a turn runs and keeps them afterwards; archived chats leave the list and refuse new turns |
| FR-22 | Choose a working directory inside a registered workspace for each conversation, by touch or by voice | V1 | Folder picker and “Chintu, new chat in FOLDER” resolve only folders inside the workspace; the agent runs and is confined there; the folder stays fixed for the conversation |
| FR-23 | Show which tools, MCP servers and skills the agent can use in the current conversation | V1 | Confined profiles list their fixed tools; `desktop` reports live MCP server status, their tools and skills, or says why only a fallback is shown |
| FR-24 | Show the connected computer's Ataria board (what needs attention today, todos and the digest) and tick items done from the phone | V1 | A ✓ button appears only when that computer's gateway reports an Ataria engine; the sheet groups the board into Needs you, Today, Later, Digest and Done; a tick or untick reaches the engine through the gateway and reverts on failure; the engine is reached only on loopback (D25, `docs/13-ataria.md`) |
| FR-25 | Open the full Ataria dashboard (digest, Work, Finance, Kids, Growth, Home, Month, past days, notes) from the phone and from the tray of any paired computer, served by the computer that runs Ataria | V1 | A one-time link (60 s, one use) sets an `HttpOnly`, `SameSite=Strict` session cookie for `/ataria/`; sessions end on revocation of the device and on restart; writes need `X-Ataria: 1`; a computer pairs with the one running Ataria like a phone (`pairing-code`, `ataria connect`) and its token is mode 0600 (`docs/13-ataria.md`) |
| FR-26 | Choose a model and tags when a chat starts, tag a chat later, and filter chats by tag | V1 | The New chat sheet offers the agent's models and a tags field; "Chintu, new chat with sonnet" and "Chintu, tag this release" work by voice; the Chats list filters by tag; a model the agent does not offer is refused (D26, D27) |
| FR-27 | Never resume a chat's session silently when it is unsafe or stale | V1 | A turn on a chat whose session was interrupted, never saved or deleted is refused with the reason and held on the phone until the owner says "recap" or "start fresh"; after ten quiet minutes opening Chintu asks "continue or start new?", and a message sent two hours after the chat's last activity is held until answered (D28, D29) |
| FR-28 | Start a chat from a Claude Code or Codex session saved in the chat's folder | V1 | Sessions saved for the folder are listed with title, agent, message count and age; picking one forks it into a new chat that continues its context, and the original session is unchanged (D30) |
| FR-29 | Allow or refuse Full access on each computer from that computer | V1 | Tray switch with a confirmation and `chintu-desktop full-access on|off|status`; the gateway restarts with the change; the phone offers Full access only where it is on and warns before using it (D31) |
| FR-30 | Keep voice notes as sessions: title, list, continue, reopen, delete and choose the folder | V1 | The file is current after every phrase; "Chintu, new note called X", "Chintu, continue note X", "finish note" or just "Chintu" work by voice; the Notes sheet continues, reopens or moves a note to the computer's Trash; a banner shows on every screen while a note records; the notes folder can be set from the phone only inside the home folder (D32) |
| FR-31 | Run Ataria's jobs on a schedule from this repository, set up per machine | V1 | `ataria.json` chooses each job's agent, times, connectors, folders and wording; jobs only read their sources and write only their own folders; a failing job never stops the board; the schedule is off until switched on (`docs/13-ataria.md`) |
| FR-32 | Send Ataria digests by WhatsApp and email | V1 | Off until switched on; only to the recipients in `ataria.json`; each message at most once; mail is always encrypted; the WhatsApp bridge is on the same computer (`docs/13-ataria.md`) |
| FR-33 | Put agent work on a board of cards: one label each, a recorded source, columns from backlog to done, and an agent only on an explicitly ticked card | V1 (flag) | Off by default (`board.enabled`); labels and their required fields are checked; creates are idempotent and edits are versioned; a card runs as an ordinary task under its label's profile; a card in flight survives a restart and never runs twice (D44, `docs/15-board.md`) |
| FR-34 | Make cards on a schedule from templates | V1 (flag) | Times on chosen days or every N minutes (at least 15) in the owner's timezone; a template whose previous card is unfinished is skipped; paused templates make nothing (D44) |
| FR-35 | Turn words into a card only when they ask for one, and read it back first | V1 (flag) | Phone phrases ("add a card", "create a task", "remind me to") and one `create_card` chat tool, allowed in every profile and able only to propose cards; a proposed card waits for an `add_card` decision (D44) |
| FR-36 | Decide from the phone: one mechanism for everything only the owner may approve | V1 (flag) | Grouped notifications with approve and deny, also with the app in the background; policies per kind (expiry, unlocked phone, single use); no timeout ever approves (D44) |
| FR-37 | Report a missing or expired sign-in that a scheduled job needs as "needs you", not as a failure | V1 | Checked before a run where it is cheap; a job that meets one says so; the board and dashboard list the action and do not count it as a failed source (`docs/13-ataria.md`) |
| FR-38 | Control the app itself by voice, directly or through the agent | V1 | Fixed phrases after "Chintu" act on the phone at once; the agent may suggest actions with a successful reply (`app_actions`), and the phone does only what is on its own list; a profile that allows more always needs the owner's yes; replayed history never acts |
| FR-39 | Continue a terminal's own Claude Code session on the phone, and take it back | V1 | `/chintu-control` hands the session over; the phone continues it only after that terminal has ended, and a turn is refused while any terminal has it open; `claude --resume` takes it back |
| FR-40 | Have an agent draft replies and posts that the owner sends | V1 (flag) | `reply` and `post` cards end in Review as text to copy or share; no tool can send them; a result sent back with a note is revised using that note |
| FR-41 | Make cards from Ataria's findings by the owner's rules | V1 (flag) | Rules live in the owner's `labels.json`; one card per item, at most 10 a day per rule; an item's words are quoted and only a draft label may be ticked by a rule; `bill` cards are the owner's own and nothing pays them |
| FR-42 | Give a review or research card what it needs to do its work | V1 (flag) | A `code-review` run reads only the diffs the gateway fetched for it and has no network; an `invest` run has web search and public pages and no files; neither can write anywhere |
| FR-43 | Run Ataria's jobs from a card or a recurring card | V1 (flag) | An `ataria` card runs the named jobs in the engine with their own confinement; the same card never starts them twice; it waits while the schedule runs and fails, without repeating, after a restart |
| FR-44 | Change code from a card, with a second agent's review and the owner's decision | V1 (flag) | The writer has only a copy without git, no network; the reviewer is read-only and uses another model when there is one; an accepted change becomes a new branch and nothing is pushed; the owner's files, hooks and current branch are untouched |
| FR-45 | Tell the owner on the phone when a card ends or a rule makes cards | V1 (flag) | Chintu's own notifications, no other channel; the lock screen shows no detail; a newly paired phone gets no old news |
| FR-46 | Open a phone chat's own session in a terminal on that computer | V1 | `chintu-desktop resume` lists the chats and opens one; `/chintu-resume` does the same inside Claude Code, where the owner types the `/resume` line it gives; refused while a turn is unfinished or another terminal has it; the phone's turns are refused until the terminal ends; `--copy` leaves the phone's chat free |
| FR-47 | Run several cards at once, beside the phone's own task | V1 (flag) | `board.parallel`, 1 to 4, 2 by default; a chat never waits for a card; the phone's tasks still run one at a time; one card never has two runs at once (D44) |
| FR-48 | Use more than one agent on a computer, each only after its limits were measured there | V1 | Every enabled runtime serves its own tasks, chats and sessions; `chintu-desktop codex on` measures files, writes, network, continuing and stopping, and writes the evidence only when all hold; a runtime that fails or changed version is left out and the gateway still starts; coding cards let another company's model review; hand-over and resume work for Codex (D48) |
| FR-49 | See what each agent did and used, and limit what cards may use in a day | V1 | `GET /api/v1/agents` and the phone's Agents page give runs, results, tokens and the agent's own cost estimate per agent, with unreported numbers shown as not reported; `board.runs_per_day` (40) and optional `board.tokens_per_day` stop new cards until tomorrow with one notification, never the owner's own tasks |
| FR-50 | Pick skills and connectors for one card | V1 | Task, reply and post cards offer the skills and connectors Claude Code reports; the run gets exactly those, connectors only with tools their server marks read-only unless the owner named a writing tool in `labels.json`; never on cards with web access; an agent cannot pick for a card it proposes |
| FR-51 | Let an agent earn finishing one kind of card without asking | V1 | After ten accepted results in a row the board asks, phone unlocked; one result sent back, moved back or failed ends it; coding changes that touch build, release or permission files, are long or were not approved by the reviewer are always shown |
| FR-52 | Open a draft pull request for an accepted coding card, with the owner's `gh` sign-in or as the owner's own GitHub App | V1 | `chintu-desktop github on` uses `gh`; only the gateway uses it, never an agent; `--app` explains the App, checks that it holds exactly Contents and Pull requests, and keeps its key where agents cannot read it; the decision names the repository before the owner accepts; only the card's branch is pushed, without force, and only when its start is already in the default branch on GitHub; nothing merges; trust alone never sends anything out |
| FR-53 | Ask up to four agents the same question, here and on another of the owner's computers, and get one merged answer | V1 | A `squad` card asks its members read-only and separately; a helper computer that is asleep or refuses is left out and named; one answer is enough; moving the card away stops every member; the merged answer and each member's own are on the card |
| FR-54 | Use Chintu on an iPhone, an iPad or in a browser without an app store | V1 | The gateway serves a web app that pairs with a one-time code and offers chats, cards, decisions, notes and agents; its files hold no secret; it loads nothing from elsewhere; a revoked device is asked to pair again |
| FR-55 | Let a chat use the computer's screen, with a tap for every risky step | V1 on Ubuntu and the Mac | Off until switched on at the computer; fixed rules allow, ask or refuse each action and unknown ones ask; a yes covers one exact action once; stopping wins over a late yes; passwords, terminals, password managers and Chintu are refused; pictures of the screen are a separate choice at the computer |
| FR-56 | Keep talking while the computer works along | V1 on Ubuntu and the Mac | Only text leaves the phone; a finished part of a sentence starts before the sentence ends; corrected words are corrected; "stop" halts within a second; risky steps wait for a tap as always; only the device that opened it is heard; silence ends it |
| FR-57 | Let Grok answer in squads | V1 on Linux | `chintu-desktop grok on` switches it on only after a measured check; it sees one folder, writes nothing there, has no shell or web tool; apps do not offer it for chats, and the gateway refuses one |

## Quality requirements

| ID | Proposed target or rule |
| --- | --- |
| NFR-01 | No intentional public ingress; use a private tailnet endpoint |
| NFR-02 | Mobile submission retries must not create duplicate task records or silently rerun a started task |
| NFR-03 | Persist accepted work before acknowledging it; do not promise recovery of actions whose outcome is unknown |
| NFR-04 | Acknowledge a task within 1 second at p95 after the gateway receives a valid submission, under a healthy single-user test load |
| NFR-05 | Target first spoken acknowledgment within 2.5 seconds at p95 after the end of a push-to-talk utterance on the agreed test network; measure all latency segments |
| NFR-06 | Recover current task state within 5 seconds at p95 after an authenticated connection is re-established |
| NFR-07 | Provide bounded queue depth, output size, run duration, and provider spending controls |
| NFR-08 | Retain no raw audio by default; make history and diagnostic retention explicit |
| NFR-09 | A provider adapter must decline unsupported permissions or continuation features instead of guessing |
| NFR-10 | Declare whether a task is read-only or can modify its workspace; enforce that through the runner's actual controls |

Latency targets are design goals, not current measurements or vendor guarantees. Provider inference, Bluetooth buffering, mobile networks, and Tailscale relay paths can materially affect them. Wake-word battery targets will be set after measuring the phone's baseline.

V1 sends no microphone audio between the phone and Ubuntu. Android speech services may themselves use a network connection unless a supported on-device recognizer and offline TTS voice are selected. Agent model inference still uses the chosen provider's connection.

## Initial scope boundaries

V1 includes local repository investigation, file summarization, and explicitly scoped development work. Browser work is available only after a supported browser tool and its profile are configured and tested. Controlling arbitrary Ubuntu GUI applications is a separate capability with its own screen-session and OS-permission requirements.

Native desktop chat import, arbitrary mouse/keyboard automation, purchases, financial trading, telephony, multiple people, and unattended privileged system administration are outside V1. Their omission does not prevent adding new tools behind the same task contract later.

## Open product decisions

The decision register in [07-decisions-and-sources.md](07-decisions-and-sources.md) is authoritative. The immediate questions are the actual audio device, intended listening mode, exact desktop-app handoff requirement, and subscription/API preference. None has been silently accepted on the user's behalf.
