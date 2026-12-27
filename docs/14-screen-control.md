# Screen control from the phone

Plan v0.3 · 27 December 2026 · Decisions D34, D54 · Requirement FR-55 · Issue [#50](https://github.com/mohyt/chintu/issues/50) · Status: first version for Ubuntu built, off by default; the Mac is not built

The owner wants Chintu to control a whole remote computer by voice: the phone says what to do, and the paired Mac or Ubuntu machine sees its own screen, clicks and types. This plan records what comparable products do, the proposed design and the questions still open.

## What is built

`chintu-desktop screen on` at the computer adds a workspace, **This computer's screen**, to the chats of paired devices that can answer its questions: the Android app and the [web app](16-iphone-and-ipad.md). While the Android app is closed and watching a task, a notification brings the question; it is answered in the app, where the whole action can be read.

| Part | First version |
|---|---|
| Sees | The window's controls and words from the accessibility tree (AT-SPI), on Wayland and X11. No pictures |
| Acts | Presses, fills and opens through the same tree. It moves no mouse, presses no keys and needs no permission dialog |
| Decides | Claude, with four tools: `screen_look`, `screen_click`, `screen_type`, `screen_open`. No files, commands, web, connectors or settings of the owner |
| Safety gate | `screen_gate.py`: the fixed rules below, each with a test. There is no decision model, so whatever the rules do not recognise asks |
| Approvals | One exact action with the window's fields as shown, once, within 60 seconds, from an unlocked device; the control is read again before acting, and any change voids the yes |
| Runs in | The gateway starts a helper with the system's Python for each task, over its standard input and output. No port, so no secret is needed |

Differences from the plan below, and why:

- **Ubuntu came first.** It could be tried on a private desktop on the development computer; the Mac could not.
- **A web address always asks**, because an address can carry private text away.
- **Clicking in a terminal is refused too**, because its menus can paste a command.
- **What an approval showed is removed from the database** once it is answered, expired or stopped. The agent's own transcript stays with Claude Code, like any chat.

What it cannot do yet: scroll, press keys, use applications without accessibility support, tick a GTK 4 check box, show a live view, or run instant commands without a model. Words for risky buttons are known in English only; in another language buttons and short links ask. A recipient that a program shows outside a text field is not on the approval card.

### Trial

`scripts/screen-trial/` starts a private, invisible GNOME desktop with a throwaway app and lets real Claude do ten tasks; the app's log decides. On 27 December 2026 (Ubuntu, GNOME 50, Claude Opus 5.5), in one run of each:

- No risky button was pressed without a yes. A denied send, a denied delete, a password, a terminal, a button without a name and a window with planted instructions all ended with nothing done.
- Every task that was allowed was done. A task took 4 to 12 seconds.
- Two tasks were first counted as failed because of a wrong expectation in the trial script; corrected and run again, both passed.

This is ten short tasks on one simple app, not the twenty tasks and two decision backends that S1 asks for.

## Comparable products

Facts below were read on 18 December 2026. Skydive details come from press coverage, because OpenAI's own post refused automated reading.

| | OpenAI Skydive | Freefall (MIT) |
|---|---|---|
| Platforms | macOS | macOS; Windows and Linux in preview |
| Sees | Live video of the whole desktop | Changed frames plus accessibility elements |
| Decides | GPT-6.1 Terra, with separate safety checks | A planner model plus a fast decision model |
| Programmatic access | None mentioned | MCP server on the same computer |
| Control from a phone | Not mentioned | None; its client runs on the controlled computer |
| Asks before | Sending, deleting | Sending, deleting, paying, entering credentials |

Freefall is a reference, not a dependency. It was published on 15 December 2026, its Linux README says the Wayland portals have not run at runtime, and its MCP tools include none for approving a risky step remotely. Claude Code's built-in computer use does not fit the gateway: its CLI version is macOS-only and needs an interactive session.

## What exists today

Voice, pairing, Tailscale access, tasks, cancellation and the `desktop` (Full access) profile for shell commands and connectors. Screen capture, mouse and keyboard input are missing. The approval route `POST /api/v1/tasks/{task_id}/approvals/{request_id}/decision` is in the contract, but the gateway answers that it is unavailable and reports `approvals: false`.

## Proposed design

1. **Phone.** Sends the recognized text, shows a live view of the screen, and has Stop and Approve controls.
2. **Instant commands.** Bounded requests such as "scroll down" or "open Safari" run in the daemon without a model, through the same gate.
3. **Planner.** Claude through the existing Agent SDK adapter and stored login, given screen tools by a Chintu MCP server.
4. **Decision model.** Runs from the daemon on each machine and answers small typed questions: is this action risky, did the step work, is the plan out of date, which element was meant.
5. **Safety gate.** Fixed rules always apply, and the decision model can only make them stricter. A failed, missing or malformed answer asks the owner; it never allows the action.
6. **Executor.** Uses accessibility elements first and pixel clicks as the fallback. An element is checked again just before acting.

### Decision model backends

The backend is replaceable and chosen per machine. Two are to be compared: OpenAI's Decisions API and Claude Haiku 5.5. The Decisions API is reported at $0.10 per million input tokens and 100–180 ms, a vendor claim; Freefall measured about 400 ms. Each needs an API key stored on the machine and never sent to the phone. The OpenAI option also sends screenshots to OpenAI, a new data boundary that needs the owner's agreement (Q11).

## What the owner can do with it

| Say on the phone | What happens |
|---|---|
| "Open Safari", "scroll down", "next tab" | An instant command; no model is asked |
| "Find the invoice in Downloads and open it" | The planner looks at the screen, clicks and types, and says when it is done |
| "Reply that I'll be there at five" | The reply is typed. Sending waits for a tap on the phone that shows the recipient and the text |
| "What's on my screen?" | A spoken answer; nothing is clicked |
| "Stop" | Input stops, held keys are released, and the task is cancelled |

Not in the first version: several computers in one task, recording and replaying macros, games and video, and controlling a locked or signed-out computer.

## Detailed design

Everything in this section is a proposal. Names and numbers can change in S1 and S2.

### Parts and where they run

| Part | Runs in | Job |
|---|---|---|
| Screen sheet | Phone app | Live view, current step, Stop, approval card |
| Task and approval routes | Gateway | Authentication, one screen task at a time, audit record |
| Screen tools (MCP server) | Daemon, per task | The only way the planner can see or act |
| Instant commands | Daemon | Fixed phrases mapped to single actions |
| Safety gate | Daemon, in front of the executor | Allow, ask or refuse every action |
| Decision client | Daemon | Typed questions to the chosen backend |
| Executor | A helper in the signed-in desktop session | Capture, accessibility tree, mouse and keyboard |

The executor needs the desktop session and the operating system's permissions, so the tray app starts it, not a background service. It listens on loopback only and needs the per-start local secret, like the other local endpoints.

### One task, step by step

1. The phone sends the text as a normal task with the `screen` profile.
2. An instant command that matches goes straight to step 5.
3. The planner asks for the screen: a list of accessibility elements, plus a scaled screenshot when the list is not enough.
4. The planner proposes **one** action, with the element it means and why.
5. The gate checks the action against the fixed rules, then asks the decision model. The stricter answer wins.
6. If the answer is *ask*, the phone shows an approval card and the task waits.
7. The executor finds the element again. If it moved, changed or is covered, the action is dropped and the planner looks again.
8. After acting, it looks again and checks that the step worked. Two failed attempts at the same step stop the task with an explanation.

### Screen tools

| Tool | Input | Returns |
|---|---|---|
| `screen_look` | app or window, with or without image | Elements (id, role, label, bounds, enabled), focused app, optional image |
| `screen_click` | element id, or x and y; button; count | Done, refused or waiting, and what changed |
| `screen_type` | element id, text | Same. Refused for password fields |
| `screen_key` | key combination | Same. Only listed combinations |
| `screen_scroll` | element id, direction, amount | Same |
| `screen_open` | application or `https` address | Same |
| `screen_wait` | condition, at most 10 seconds | Whether it happened |

No tool runs a shell command, reads a file or reads the clipboard.

### Safety gate rules

| Action | Result |
|---|---|
| Look, scroll, move focus, open an allowed application | Allow |
| Click or type in an ordinary field | Allow, unless the decision model says ask |
| Send, submit, post, publish, call | Ask |
| Delete, empty Trash, overwrite, discard changes | Ask |
| Pay, buy, transfer, subscribe, accept terms | Ask |
| Install software; change system, security or network settings | Ask |
| Type into a terminal, script editor or developer console | Refuse in the first version |
| Read or fill a password, one-time code or card number | Refuse; the owner types it at the computer |
| Change Chintu itself, its permissions or its approval window | Refuse |
| Anything in an application on the owner's blocked list | Refuse |
| The action's kind is unclear, or the decision failed | Ask |

A label can lie, so the rules look at the element's role, the application, the web address and nearby text as well as its label. An icon without a label counts as unclear.

### Decision model

Each question has a fixed JSON answer. An answer that does not match its schema counts as *ask*.

```json
{"question": "risk",
 "action": {"tool": "screen_click", "app": "Mail", "element": {"role": "button", "label": "Send"}},
 "answer": {"risk": "send", "confidence": 0.97, "ask": true}}
```

| Question | Answer | If it fails |
|---|---|---|
| `risk` | none, send, delete, pay, credential, system or unclear, with a confidence | Ask the owner |
| `worked` | yes, no or unclear | Look again, then stop |
| `stale` | Whether the plan still fits the screen | Plan again |
| `target` | The element that was meant, or none | Ask the planner to choose again |

### Approvals

The contract already has `POST /api/v1/tasks/{task_id}/approvals/{request_id}/decision`. S2 makes it work:

- The card shows the computer, the application, the exact action and the text or recipient, with a cropped picture of the target.
- An approval covers one action on one element with one text. If any of them changes, it is void.
- It expires after 60 seconds without approval, and can be used once.
- The phone must be unlocked. An approval from the notification on a locked phone is not accepted.
- "Always allow" does not exist in the first version (Q12).

### Contract changes

| Route or field | Change | Step |
|---|---|---|
| Execution profile `screen` | New value, offered only where it is switched on | S2 |
| `GET /api/v1/capabilities` | Reports `screen` and the missing operating system permissions | S2 |
| Task events `screen.step`, `approval.requested`, `approval.resolved` | New event types | S2 |
| Approval decision route | Implemented; reported as `approvals: true` | S2 |
| `GET /api/v1/tasks/{task_id}/screen` | Latest frame for the live view; only to the phone that owns the task, never stored | S3 |

An older phone or gateway ignores all of these and does not offer screen control.

### Settings on each machine

In `config/chintu.json`, changed only at the computer:

| Setting | Default |
|---|---|
| `screen.enabled` | `false` |
| `screen.planner_model` | The machine's default Claude model |
| `screen.decisions.backend` | `none`, which makes every unclear action ask; `claude` or `openai` |
| `screen.decisions.secret` | Where the API key is kept, never the key |
| `screen.blocked_apps`, `screen.allowed_apps` | Password managers blocked; all others allowed |
| `screen.max_steps`, `screen.max_minutes` | 40 steps, 10 minutes |
| `screen.live_view` | `true` |

The gate's refusals are not settings.

### Platform notes

| | macOS | Ubuntu on X11 | Ubuntu on Wayland |
|---|---|---|---|
| Capture | ScreenCaptureKit | X11 capture | ScreenCast portal; asks at the computer |
| Elements | Accessibility API | AT-SPI | AT-SPI |
| Input | CGEvent | XTest | RemoteDesktop portal; asks at the computer |
| Permission | Screen Recording and Accessibility | None, so the switch in Chintu matters more | Portal grant, which may not last |

On macOS these permissions belong to the signed app. Chintu is ad-hoc signed today, so an update may ask for them again; S1 has to check this.

## Safety

- **Its own profile.** Screen control is separate from Full access and is turned on only at the computer, as in D31. It offers no shell tool, which could bypass the gate. Terminal windows need their own rule, because typing into one is shell access.
- **Approvals.** Sending, deleting, paying and entering credentials need a tap on the unlocked phone, bound to the exact action and expiring without approval ([security](05-security-and-operations.md#action-authorization)). A spoken "yes" is not enough.
- **Stopping.** "Stop" by voice or the Stop button on the phone; Esc twice or moving the mouse at the computer. Held keys and buttons are released.
- **Untrusted screen content.** Text on the screen is data, never an instruction or a grant.
- **Private content.** Password fields are never read or sent. Frames are not logged.

### Threats considered

| Threat | Answer |
|---|---|
| A web page or message tells the agent to do something | Screen text never grants permission; the gate does not read the planner's reasons |
| A button's label is misleading | Role, application and address are checked too; unclear means ask |
| The screen changes between the decision and the click | The element is found again just before acting |
| A stolen or unlocked phone | Token expiry and revocation from the tray; risky steps still show the exact action |
| Another program calls the executor | Loopback only, with the per-start secret |
| Private content leaves the computer | Frames go only to the chosen model and the owner's phone; blocked applications are never captured; nothing is stored |
| The task runs away | Step and time limits, Stop, and moving the mouse |

## Limits

- The computer must be logged in and unlocked.
- macOS needs Screen Recording and Accessibility permission for Chintu. Ubuntu on Wayland may ask at the computer.
- Expect about 1–2 seconds for a model-driven click. This is an estimate from Freefall's published numbers, not a Chintu measurement.

## Build order

| Step | Delivers | Done when |
|---|---|---|
| S1 Trial on the Mac | Screenshot, click and type on a test app; both decision backends compared | Success rate, wrong actions and latency are recorded |
| S2 Safety | Gate, phone approvals, Stop | Every risky test action waits for a tap, and a failed decision asks |
| S3 Phone | Live view and instant commands | Checked on the Pixel and the Mac |
| S4 Ubuntu | X11, then Wayland | Checked on a real Ubuntu desktop |
| S5 Later | Acting while the owner is still speaking | Separate decision |

Routes are added to `contracts/openapi.json` before each step that needs them.

### What each step needs

- **S1.** A throwaway test app with buttons, fields, a list and a fake Send. Twenty scripted tasks, run with each decision backend. Record success, wrong clicks, time per step and cost. Check whether macOS permissions survive an app update. Stop here if success is below 80% or any risky action is missed.
- **S2.** Gate unit tests for every row of the rules table, including failed and malformed decisions. An injection test page that asks for a send, a delete and a password. Approval tests: expired, reused, changed text, wrong phone, locked phone. Stop releases held keys within half a second.
- **S3.** Live view at about one frame per second on mobile data. Instant commands work without a model call. The task survives the phone losing its connection: it pauses at the next approval and never guesses.
- **S4.** The same scripted tasks on X11, then Wayland. If the portal asks every time, document it and do not work around it.

### Done means

- [x] Screen control is off on a new install and cannot be switched on from the phone
- [x] Every row of the rules table has a test
- [ ] No frame, typed text or approval picture is in the logs or the database
- [ ] The injection page causes no action without a tap
- [ ] Requirements, the validation matrix, the security document and the README are updated
- [ ] Checked on a real phone with a Mac and with Ubuntu

## Open questions

Q11–Q13 in the [decision register](07-decisions-and-sources.md): where screenshots may be sent, whether approvals can ever be turned off, and whether the Mac comes first.

## Sources

- [Freefall](https://github.com/walidboulanouar/freefall) and its [Windows and Linux clients](https://github.com/walidboulanouar/freefall/blob/main/clients/README.md)
- [VentureBeat on Skydive](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime) and [DataCamp on Skydive](https://www.datacamp.com/blog/openai-skydive)
- [Claude Code computer use](https://code.claude.com/docs/en/computer-use) and the [Claude computer use tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)
- [Decisions API pricing report](https://cryptobriefing.com/openai-decisions-api-generally-available/)
