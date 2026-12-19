# Screen control from the phone

Plan v0.1 · 19 December 2026 · Decision D34 · Status: proposed, nothing built

The owner wants Chintu to control a whole remote computer by voice: the phone says what to do, and the paired Mac or Ubuntu machine sees its own screen, clicks and types. This plan records what comparable products do, the proposed design and the questions still open.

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

## Safety

- **Its own profile.** Screen control is separate from Full access and is turned on only at the computer, as in D31. It offers no shell tool, which could bypass the gate. Terminal windows need their own rule, because typing into one is shell access.
- **Approvals.** Sending, deleting, paying and entering credentials need a tap on the unlocked phone, bound to the exact action and expiring without approval ([security](05-security-and-operations.md#action-authorization)). A spoken "yes" is not enough.
- **Stopping.** "Stop" by voice or the Stop button on the phone; Esc twice or moving the mouse at the computer. Held keys and buttons are released.
- **Untrusted screen content.** Text on the screen is data, never an instruction or a grant.
- **Private content.** Password fields are never read or sent. Frames are not logged.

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

## Open questions

Q11–Q13 in the [decision register](07-decisions-and-sources.md): where screenshots may be sent, whether approvals can ever be turned off, and whether the Mac comes first.

## Sources

- [Freefall](https://github.com/walidboulanouar/freefall) and its [Windows and Linux clients](https://github.com/walidboulanouar/freefall/blob/main/clients/README.md)
- [VentureBeat on Skydive](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime) and [DataCamp on Skydive](https://www.datacamp.com/blog/openai-skydive)
- [Claude Code computer use](https://code.claude.com/docs/en/computer-use) and the [Claude computer use tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)
- [Decisions API pricing report](https://cryptobriefing.com/openai-decisions-api-generally-available/)
