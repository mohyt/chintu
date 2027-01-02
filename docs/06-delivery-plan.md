# Delivery plan and validation

Design v0.2 · 10 October 2026

**Current phase: parallel implementation authorized on 10 October 2026.** The owner accepted Android speech recognition, text-only communication with Ubuntu, and Android speech playback. Android (M1/client side of M2), gateway/task handling (M2/M4), and adapters (M3) work from the shared [API contract](08-api-contract.md). Device and real-provider acceptance tests remain pending; local checks are reported separately.

The [build readiness record](validation/2026-10-10-build-readiness.md) covers fresh Python installation, full specification validation, operator configuration, trial tooling, and Android build restrictions. Follow [the concrete setup sequence](09-setup-and-first-demo.md) for the next device gates.

The owner subsequently requested the [Chintu experience redesign](10-chintu-experience.md): animated persona, selectable Bluetooth/phone audio, multiple paired Tailscale computers, and spoken destination switching. This extends M1/M2 and foreground conversation without claiming completion of M8 background wake detection. See [redesign verification](validation/2026-10-10-experience-redesign.md); basic playback in the earlier app passed by owner report, while redesigned-device acceptance remains pending.

## Delivery approach

Test each boundary with a controlled substitute before connecting real components. Android speech can use an echo reply; transport can use typed text; adapters can use a local client; the task manager can use a scripted adapter. An isolated pass proves that component only. M5 connects the pieces, and M7 establishes V1 readiness.

| Phase | Deliverable | Depends on | Independent demonstration |
| --- | --- | --- | --- |
| M0 — Setup inventory | Named devices, accounts, workspace, and test fixtures | None | Record prerequisites and unresolved decisions |
| M1 — Android speech | Push-to-talk, transcript, Android TTS, audio routes | Phone/language details from M0 | Speak → see text → hear an echo; no Ubuntu or agent |
| M2 — Private text transport | Pairing, authenticated text requests and events | Phone/Ubuntu/Tailscale details from M0 | Type on phone → receive a scripted reply from Ubuntu; no speech or agent |
| M3 — Local agent adapters | First agent, then second, behind a common contract | Account/workspace choices from M0 | Local text client → real agent task and follow-up; no phone |
| M4 — Durable task manager | SQLite, queue, attempts, event replay, reconciliation | Agreed adapter/event contract | Local client + scripted adapter; no real provider or phone |
| M5 — First voice task | M1–M4 connected with one real agent | M1, M2, first passing M3 adapter, M4 | Speak → real read-only task → hear recorded result |
| M6 — Both agents and controls | Provider selection, clarification, approvals, cancellation | M5 and both M3 adapters | Repeat the same control scenarios separately with each provider |
| M7 — V1 reliability | Physical-device faults, supervision, limits, restore | M6 | Daily-use exercise and recovery evidence |
| M8 — Optional hands-free | Wake word; full duplex only if separately validated | M7 and a confirmed listening requirement | Local wake detector first; integrate bounded recognition later |

M1, M2, and M3 can be developed and tested separately after their own prerequisites are known. M4 can start once the contract is agreed, using fixtures even if a real adapter is unfinished. No calendar estimate is committed before the relevant compatibility results.

## Common test contract and evidence

Use the behavioral interfaces in [04-agents-and-contracts.md](04-agents-and-contracts.md), concrete [HTTP contract](08-api-contract.md), and [local adapter protocol](../contracts/adapter-protocol.md) across real and scripted adapters. Scripted fixtures exercise available lifecycle events without inference or real workspace effects; unimplemented question/approval support must remain explicitly unavailable.

For each phase, record the date, device/OS/runtime versions, selected engines/languages, inputs, expected versus observed results, pass/fail, and known gaps. Store written results under `docs/validation/`, for example `m1-android-speech.md`. The [local implementation baseline](validation/2026-10-10-local-baseline.md) records fixture checks separately from pending device/provider gates. Keep secrets and raw audio out of ordinary evidence. Record timings separately for recognition, transport, durable acceptance, execution, and TTS startup. Agree on the recognition corpus and accuracy target before M1 testing; publish failures as well as successes.

## M0 — Setup inventory

Record the phone/Android version, Bluetooth device, Ubuntu version/hardware, Tailscale availability, first workspace, selected language, and allowed execution profile. Confirm supported provider sign-in and billing choices and whether dedicated agent sessions satisfy the requirement. Keep unanswered questions visible in [07-decisions-and-sources.md](07-decisions-and-sources.md).

**Independent check:** review the inventory without installing or running the application. Each later phase may proceed when its own prerequisites are known; an agent account decision does not block a phone speech experiment.

**Pass:** a named target setup and harmless fixture workspace exist for the next authorized test. No credential export or unsupported desktop-chat protocol is planned.

## M1 — Android speech, without Ubuntu

Build a small native screen with push-to-talk, final editable transcript, type fallback, an echo/speak control, stop playback, and visible speech-service status. Use `SpeechRecognizer` and `TextToSpeech`; prefer available on-device recognition and offline voices. Make network-backed Android recognition an explicit choice. No OpenAI speech API is used.

**Independent checks:**

- Speak the agreed corpus; compare final text and recognition timing. Exercise correction and repeat recording; partial text never submits work.
- Speak fixed replies through Bluetooth and phone output, then interrupt playback with a control or new push-to-talk turn.
- Test actual recognition-service input, Bluetooth loss, a phone call, microphone denial, missing engines/languages, and offline behavior. Airplane-mode testing should re-enable Bluetooth if needed.

**Pass:** the agreed corpus meets its recorded target, route/fallback behavior is demonstrated on the real devices, and unsupported offline behavior is accurately reported. Missing speech support leaves typing and readable replies usable. Foreground-service setup alone does not prove screen-off recognition.

## M2 — Private text transport, without speech or agents

Build the loopback gateway, Tailscale access, local enrollment, revocable phone credential, typed request screen, and bounded scripted text/event replies. Validate the protocol version and authorization for requests and subscriptions.

**Independent checks:** type on the phone and receive an echo on Wi-Fi and cellular; drop/reconnect the connection; reject wrong/revoked credentials; inspect payloads for text and task metadata only. Revocation closes live subscriptions. Label echo responses as test replies, not accepted agent jobs.

**Pass:** an enrolled phone reaches Ubuntu privately and reliably, unauthorized access is rejected, and no audio is transmitted. This phase proves transport, not durable execution or guaranteed background notifications.

## M3 — Agent adapters, without the phone

Use a local text client and a harmless workspace fixture. Validate the chosen first provider, then the second independently. Pin each runtime/schema and record its supported authentication, session, progress, permission, continuation, and interruption capabilities.

**Independent checks:** summarize a known fixture, ask a follow-up in the same provider session, observe a failure, request cancellation, and exercise a real runtime approval when supported. Attempt out-of-scope access to test the intended inspect profile. Pass spoken-looking text and shell metacharacters as structured instruction data, never launcher shell syntax.

**Pass:** the adapter reports traceable results and real session identity, respects the tested execution boundary, and explicitly rejects unsupported operations. M5 may use the first passing adapter; full support for both providers waits for M6. Never substitute API billing or a global permission bypass silently.

## M4 — Durable task manager, with a scripted adapter

Deliver SQLite task/event storage, registered projects, a bounded queue, workspace serialization, submission/message deduplication, attempts, approval records, and recovery reconciliation. Exercise the manager through a local client before integrating Android.

**Independent checks:** retry a submission after losing its response; conflict on the same key with changed content; replay events after a cursor; cancel queued/running work; expire an approval; race completion with cancellation; terminate/restart the manager; simulate unknown worker ownership and a failed database commit.

**Pass:** acceptance follows a durable commit; duplicates do not launch another attempt; history survives restart; unsupported profiles fail before launch; uncertain work is marked interrupted rather than silently relaunched. Expiry/replay cannot grant permission. Scripted passes must later be repeated with real process behavior in M6–M7.

## M5 — First end-to-end voice task

Connect Android speech, private transport, the durable manager, and one passing agent adapter. Use a known read-only fixture and visible project/provider/task selection. Route a small command vocabulary to explicit operations; unclear project/task references require clarification. Supply concise speech-ready result text from the adapter, grounded in the recorded outcome.

**Independent integration checks:** say “Summarize this project,” observe one task ID, hear acceptance after commit and the result after completion, ask one follow-up, and compare spoken messages with the task view. Disconnect the phone after acceptance; confirm work continues and the result is available after reconnecting. Inspect transport payloads and speech/event deduplication.

**Pass:** one real voice request produces one useful traceable task and spoken result. Old replayed progress is not automatically spoken. Stopping playback leaves the job running. Failure is spoken/displayed as failure. This is the first useful demo, not the V1 release.

## M6 — Both providers and complete task controls

Run the same fixture/control scenarios separately for Claude and Codex. Deliver provider selection, same-session follow-ups, ordinary clarifications, task-scoped approvals, artifact retrieval, and reconciled cancellation. Use an explicitly permitted fixture edit only after the develop profile is validated.

**Independent checks:** change the default provider without changing an existing task; answer a named question; allow/deny/expire/replay an actual approval; cancel queued and running jobs; resolve completion races; verify artifact authorization and visible known partial effects. New privilege grants use the unlocked authenticated UI; speech alone does not elevate permissions. Test unsupported active steering explicitly.

**Pass:** both adapters satisfy their advertised V1 contract, with accurate UI/speech outcomes and no approval bypass or competing runner. A missing required capability blocks that provider's V1 sign-off rather than being hidden by a fixture pass.

## M7 — Reliability and daily-use release

Deliver supervision, tested worker ownership/restart handling, bounded output/queue/runtime, retention, operational configuration, and consistent backup/restore. Complete the validation matrix below and verify every V1 requirement.

**Independent checks:** repeat network loss, Bluetooth loss, calls, app suspension, speech-engine failure, provider outage, host suspend, logout/reboot, disk failure, oversized output, and database/artifact restore. Measure NFR-04 through NFR-06 on documented network conditions. Validate supported background playback/listening on the actual phone separately from foreground operation.

**Pass:** ten representative daily-use tasks include a deliberate disconnect and clarification, with no unexplained duplicate execution or false success. Recovery restores state without replaying external effects. Report missed latency targets and unsupported background behavior explicitly. Owner stop-all and client revocation work. Reliable offline-phone alerts remain a separate push-delivery feature.

## M8 — Optional hands-free behavior

Choose and test a local wake-word engine independently of Ubuntu and the standard Android recognizer. After validation, use it to activate bounded recognition turns. Full duplex, echo control, and spoken barge-in require a separate acoustic test; repeatedly restarting `SpeechRecognizer` is not an always-listening design.

**Independent checks:** agree on a corpus, noise conditions, observation period, false-wake/miss targets, and battery budget; then measure on the target phone. Test lock, calls, Bluetooth reconnect, process termination, reboot behavior, and self-triggering from TTS.

**Pass:** the agreed detection/battery targets and explicit session controls work on the selected hardware. Keep push-to-talk available. No promise of hidden listening, automatic reboot recovery, or suspended-phone delivery follows from this phase.

## Validation matrix

| Scenario | Expected result | Requirements |
| --- | --- | --- |
| Duplicate submission with lost first response | One task ID and one attempt; no duplicate execution | FR-08, NFR-02 |
| Same key with changed instruction | Conflict and original task unchanged | NFR-02 |
| Disconnect before server acceptance | No success claim; explicit retry can establish acceptance | FR-12, NFR-03 |
| Disconnect after acceptance | Work continues; ordered events replay on reconnect | FR-07–08 |
| Event cursor older than retained history | Current snapshot plus a new valid cursor | FR-15 |
| Gateway dies after worker starts | Attempt reconciled or marked interrupted; no blind relaunch | NFR-03 |
| Provider completes during cancellation | One reconciled terminal state with accurate outcome | FR-09, FR-12 |
| Approval expires, is replayed, or changes target | No new action is authorized | FR-10 |
| Permission already granted for this task | Routine authorized steps proceed without repeated prompts | FR-10 |
| Prompt contains shell metacharacters | Treated as instruction data, not launcher shell syntax | NFR-10 |
| Project includes an out-of-scope symlink or hook | Runner policy enforced; no ungranted access/execution | NFR-10 |
| `inspect`/`develop` task reads or edits outside the workspace (absolute path, `~`, `..`, symlink) | PreToolUse hook denies; task reports the refusal | NFR-10 |
| Local process or rebinding page calls `/pair` or `/local/*` without the local secret | Generic 403; no enrollment secret minted | NFR-10 |
| Second paired phone reads or cancels the first phone's task | 404; task unchanged | FR-04 |
| Phone credential unused for longer than `token_ttl_days`; one in use; pairing again with the old one | 401 when unused; use renews it; pairing again with a fresh code keeps the client ID, chats, tasks and notes, and the old credential stops working; an unknown old credential gives a new, empty client. Gateway tests pass; phone check pending | FR-04, D36 |
| Eleven pairing attempts within a minute | 429 with `Retry-After`; secrets unaffected | NFR-10 |
| Agent claims success but execution failed | UI and speech report recorded failure | FR-07, FR-12 |
| Provider rate limit or expired login | Clear blocked/failure state and bounded recovery | FR-12 |
| Disk full while submitting | No acknowledgment of an unrecorded task | NFR-03 |
| Artifact ID/path tampering | Denial without reading arbitrary host files | FR-04 |
| Oversized worker output | Bounded memory and preserved lifecycle events | NFR-07 |
| Bluetooth route lost or phone call arrives | Audio pauses safely and shows the reason | FR-01–03, FR-12 |
| Headset disconnects during a turn | Discard the interrupted capture, confirm phone fallback, and require repetition | FR-03, FR-16 |
| Voice switches between two paired computers | Confirm authenticated target, retain audio route, and route only subsequent tasks to the selected host | FR-17–18 |
| Unknown/ambiguous/offline destination | Preserve previous destination and draft; no command becomes an agent task | FR-12, FR-18 |
| Acceptance arrives after app backgrounds | Persist accepted identity and clear only the matching submitted draft; no stale draft resend on reopen | FR-08, FR-17, NFR-02 |
| Result arrives while hands-free is listening | Hold reply until recognition ends; never speak over capture or replay old catch-up events | FR-07, FR-19 |
| Stop-playback control or new push-to-talk turn during TTS | Speech queue clears locally; job continues; spoken cancel while listening is a separate request | FR-11 |
| Desktop asleep | Host unavailable; no false “started” response | FR-12 |
| Phone app suspended | No guarantee of live delivery; results retained for reconnect | FR-07–08 |
| Partial recognizer result changes before final text | No task is submitted from partial text | FR-01, NFR-02 |
| Recognition unavailable or selected language missing | Visible error and editable/typed input; no silent online fallback | FR-01, FR-12 |
| Android TTS unavailable or selected voice missing | Result remains visible as text; job state unchanged | FR-02, FR-07, FR-12 |
| Assistant playback enters the microphone | V1 stops playback before listening; no task from the assistant's own speech | FR-01, FR-11 |
| Phone reconnects and receives old events | History restored without narrating stale progress or duplicating speech | FR-07–08 |
| Inspect phone-to-Ubuntu request/event payloads | Text/task data only; no microphone audio | FR-01, NFR-08 |
| Finish a dictated note | One OKF `Chintu Note` file (frontmatter `type`, `id` = file stem, `finished_at`, `generated`, `sources`) in a bundle with `index.md` and `log.md`; an empty note writes nothing | D22, D32 |
| Claude Agent SDK task per profile (`inspect`, `develop`, `desktop`), follow-up, cancel, SDK error, stream loss | Fake-SDK tests pass; `desktop` refused unless listed; one real inspect call recorded; permission prompts denied visibly | FR-05–06, FR-08–10, NFR-07 |
| Two turns in one conversation, by voice and by chat | Second turn resumes the first turn's session in the conversation's folder; gateway tests pass; real two-turn recall on the phone pending | FR-20, FR-21 |
| Event stream: replay from `Last-Event-ID`, live push, heartbeat, revocation, per-client and total limits, shutdown with an open stream | Gateway stream tests pass; on a real socket the first event arrived 35 ms after submission and shutdown finished in 3.2 s; parser tests pass; phone reconnect on network change pending | FR-07, FR-21, NFR-06 |
| Stream unavailable (older gateway, `401`, stream drops, app backgrounded) | Phone keeps polling with its persisted cursor; no event lost or spoken twice | FR-07–08, NFR-02 |
| Long reply streamed into the chat | Steps and reply text appear while the turn runs; streamed text equals the full reply even past the 2,000-character `output`; backfilled and live events rebuild the same transcript; adapter, gateway and transcript tests pass; device check pending | FR-21 |
| New chat by button, by “Chintu, new chat” and after a Settings change | Fresh conversation and session; old chat stays listed; voice parser tests pass; device acceptance pending | FR-20, FR-22 |
| Working directory outside the workspace (`..`, absolute, `~`, escaping symlink), missing, or deleted after creation | `422`/`404` at creation; `409` on the next turn; worker never runs outside the registered workspace | FR-22, NFR-10 |
| Model per chat: default, chosen, by voice "with sonnet", one the agent does not offer | Adapter tests (model per task, refused model); gateway tests (pinned model, `422` with the allowed list); voice parser tests; device check on the Mac and the Pixel pending | FR-26, D26 |
| Tags: at creation, `PATCH`, filter, "Chintu, tag this X" | Gateway tests (sorted unique tags, `tag` filter, `PATCH` title and tags); voice parser tests; device check pending | FR-26, D27 |
| Turn on a chat whose last reply was interrupted, that never saved a session, or whose session file is gone | `409 session_unavailable` with the reason; `recap` starts a new session primed with the chat (prompt carries the recap, snapshot keeps the owner's words); `fresh` starts clean; gateway tests pass; phone recap/fresh prompt device check pending | FR-27, D28 |
| Opening after ten quiet minutes; sending two hours after the last activity | Policy and answer core tests pass; spoken and tapped answers on the Pixel pending | FR-27, D29 |
| Fork a saved Claude Code or Codex session | Fake SDK reports a new session with `fork_session`; Codex `exec fork` fixture; gateway lists sessions by folder, refuses another agent's or an unavailable one, and the first turn forks then later turns resume the fork; Mac device check pending | FR-28, D30 |
| Home folder workspace with Full access; workspace switch on New chat | Gateway test: added only with Full access, `desktop` only, never twice, folders listed; Android build and lint; Pixel check pending | FR-29, D45 |
| Full access switch in the tray and the CLI | Desktop tests: status, on, off, atomic 0600 write, confirmation item, restart only of a gateway the tray started; Mac tray check pending | FR-29, D31 |
| Note sessions: write-through, reopen, list, Trash delete, swapped link, folder setting, voice commands, banner | Gateway tests (file current after each chunk, `Continued` heading, open first, Trash move and repeat, link refused with `409`, folder outside home `422`); voice parser and note-ending tests; Pixel and Mac device check pending | FR-30, D32 |
| `CHINTU_HOME` layout and one-time migration | Desktop layout tests (modes, database follows the config, migrate once, custom database left alone, checkout `var/` untouched); gateway CLI reads `$CHINTU_HOME/config/chintu.json` | D33, D39 |
| First-install setup questions (`chintu-desktop setup`) | Desktop tests (nothing written before confirmation, config accepted by the gateway loader, recorded folder found again, existing projects keep their ids); installer test on a pseudo-terminal | D33 |
| Folder of an interrupted task and a conversation inside or above it; release from the phone and the tray; an interrupted read-only task | Turn refused with `409 workspace_interrupted` naming the task; siblings still run; after release the folder takes work and the task is not run again; read-only blocks nothing. Gateway, tray and answer tests pass; phone check pending | FR-22, NFR-03, D35 |
| Commands and file tools in `inspect` and `develop` against keys, Chintu's files, startup files, outside folders, the internet, AppleScript, `open`, `launchctl` and the gateway's own port | All refused in a live run with Claude on a Mac (20 December 2026), while work inside the folder succeeded; adapter tests pass. On Ubuntu 26.04 the stock AppArmor profile stopped the sandbox, which the gateway now detects and answers by leaving commands out; after `scripts/allow-claude-sandbox.sh` the same attempts, `systemd-run` included, were refused there too (Claude Code with the generated settings; a run through the installed gateway is pending) | NFR-10, D37 |
| News job beside private jobs | Only `news` has web search; it reads its own folder and the feeds, not the mail extracts, family names or Done ticks; a flow or folder setting that would change that fails the job; a profile without `jobs.news` keeps its digest. Runner and setup tests pass; live run pending | D38 |
| One Chintu folder and one vault (D39) | A new install uses `~/chintu` with `vaults/main`, and notes go to its inbox; a folder from an earlier release, a recorded vault and a `notes_dir` already set are kept; Ataria takes the vault from Chintu's settings; the installer picks the same folder as the app. Desktop, gateway and Ataria tests pass; a real install is pending |
| Running programs in `services/` (D39) | One file each for the tray, gateway, engine and the programs named in `config/chintu.json` (systemd, launchd or a port); rewritten on a change and once a minute; an old record reads as unknown. Desktop tests pass; the tray on both systems is pending |
| Chintu without a desktop (D42) | `background` starts the gateway and engine, starts one again after it is killed (5, 15, 60, 300 s), records itself in `services/`, stops both on SIGTERM; `install-service` writes, enables and starts the unit; `pair` prints the QR code; the installer offers it without a desktop session. Desktop and installer tests pass, and a run on the Mac killed and restarted the gateway; Cobra after boot is pending |
| Phone screens and chats (D43) | Chat list, chats, settings and forms open as screens of their own with ‹ and the back gesture; a chat goes back to the list; 💬 beside the mic; 🔊/🔇 in a chat mutes that chat's replies only, never voice-command answers; a chat can be renamed from its title or by holding it in the list; the message box stays above the keyboard on Android 15; no idle suggestion line. Core tests and lint pass; checked by the owner on a Pixel 9 Pro |
| Ataria dashboard from the apps | Opened from the Chintu app (Chrome on Android, from an intent) and from the Mac menu bar, the dashboard keeps its session (checked by the owner on a Pixel 9 Pro and a Mac against Cobra); the manifest and icon answer without a session, so Chrome can offer "Install app" (served on Cobra; the install itself is not yet confirmed); an earlier day's board names its day; a later successful run cleared an old run's warning on Cobra. Gateway and Ataria tests pass |
| Installer without a terminal | Run where `/dev/tty` exists but cannot be opened (an agent's `!`, cron, CI), the installer uses defaults and asks nothing instead of failing at the Ataria question. Installer test passes |
| Board, phase 1 (D44) | Off by default: every board route answers `404 board_disabled` and Info lists no feature. When on: cards, templates and decisions per the contract, label and field checks, idempotent creates, versioned edits, templates on a fake clock (overlap skip, pause), card runs through the scripted adapter (review with a decision, approve to done, deny to backlog, failure to failed), `needs_unlock` and single-use decisions, recovery after a restart without double runs, and the `create_card` sink (`services/gateway/tests/test_board.py`, 29 tests). The adapter offers `create_card` in all three profiles only with a sink (`test_card_tool.py`, 6). Phone card logic and voice phrases: `CardBoardTest`, 106 assertions. Not yet run against a real gateway, agent or phone |
| Sign-ins that need the owner (FR-37) | Run reports accept `needs_you` with an action; the GitHub CLI is checked before a run with a fake `gh`; sign-in phrases are reclassified; `needs_you` is kept out of failures on the board and dashboard (`services/ataria/tests/test_health.py`, 15 tests). Not yet run on a real computer |
| App control by voice and by the agent (D46) | Adapter tests (off by default, checked values, only a successful turn carries actions, same list as the contract), phone core tests (phrases, allow-list, which change needs a yes); Android build and Pixel check pending | FR-38 |
| Session handover from a terminal (D47) | Gateway tests with a real process as the terminal (refused while it runs, same session without a fork after it ends, local proof, folder outside the workspaces), process-list tests, command and skill-file tests; a skill's command does receive the session ID (checked with Claude Code 2.1.358); a phone run pending | FR-39 |
| Phone chat in a terminal (D47) | Gateway tests with a real process as the terminal (refused while a turn runs, for a second terminal and without the local proof; turns and follow-ups refused until it ends), command and skill-file tests. Linux, Claude Code 2.1.358, a separate gateway and a scripted phone client: the command and the skill each opened the chat with its history, a turn was refused meanwhile, and the next turn after `/exit` knew what was said in the terminal. The phone app and macOS pending | FR-46 |
| Draft cards and revisions (D44, phase 2) | Gateway test: a message is required, the run is read-only, the prompt marks the message as quoted, a note sent back reaches the next run with the last result; Android build; a draft by a real agent and a phone run pending | FR-40 |
| Triggers and bills (D44, phase 2) | Gateway tests: one card per item, the daily limit, done items ignored, a rule that ticks a working agent refused, a broken file ignored, an unreachable engine only pauses, a bill cannot go to an agent; a run against a real Ataria board pending | FR-41 |
| Review and research cards (D44) | Adapter test: a web run gets only web tools, and local, private and non-https addresses are refused; gateway tests: index and diffs, long diffs cut, only repository names reach `gh`, a failed preparation starts no agent, the folder is deleted. Real agent, 24 Dec 2026: a research run searched the web and was refused a local file; a review run read a real pull request's diff. A run from the phone pending | FR-42 |
| Ataria jobs from the board (D25, D44) | Engine tests: one run per id, busy, unknown after a restart, malformed and unauthenticated requests refused; gateway tests: the card's states, no gateway task, an engine that does not answer; a real job from a card pending | FR-43 |
| Coding cards (D44, phase 3) | Gateway tests with real git: write, review, correct, review; unlock needed; the branch holds only the change; the owner's edits, branch and hooks untouched; a planted `.git` never runs; objections shown; no change adds no branch. Real agents on two models, 24 Dec 2026: the reviewer asked for changes, the writer corrected, the reviewer approved, and accepting added the branch. A run from the phone pending | FR-44 |
| Card notices (D44) | Gateway tests: notices for done, failed and new cards, 500 kept, a new phone starts from now; core test for titles; Android build; a run on the phone pending | FR-45 |
| Cards at once (D44) | Gateway tests: two cards and a phone task run together, a third card and a second phone task wait, a card whose run is still stopping is not started again, an interrupted card does not block the workspace; real agents, 26 Dec 2026: two coding cards and a phone task at once, the phone answered in 4 s and each card made its own branch; a run from the phone pending | FR-47 |
| Several agents (D48) | Gateway tests: routing, stopping, an unusable runtime left out, on/off only after a passed check; adapter tests: Codex's explicit limits, a leak or a blind probe fails the check. Codex 0.163.0 on Linux, 26 Dec 2026: limits held in both modes, a task, its continuation and a stop worked; the same with 0.180.0. A coding card written by Claude was reviewed by Codex, which asked for changes that Claude then made (the second review was not awaited); a live Codex terminal was handed over. Codex on macOS and a run from the phone pending | FR-48 |
| Statistics, limits, picks, trust (D49) | Gateway and adapter tests: counting, unreported numbers, the daily limit, grants by exact name, a connector that is gone, earning and losing trust, guarded files. Real Claude Code on Linux, 26 Dec 2026: a run with one picked skill and one picked tool used both, and was refused another tool and another skill. The phone pages are not tried yet | FR-49, FR-50, FR-51 |
| Pull requests (D50) | Gateway tests with a fake GitHub, a real key checked by openssl and a real push to a local repository: scope of the token, refusals, retries, setup, and that only accepting sends anything. Not yet run against GitHub: it needs the owner's App | FR-52 |
| Squads (D51) | Gateway tests with a second, real gateway: merging, a sleeping helper, one that falls asleep, stopping, the private pairing file. Real agents on Linux, 26 Dec 2026: Claude and Codex on one gateway and Claude on a second one answered, and the merge named the right difference, in 26 s. A run with the owner's Mac over Tailscale is pending | FR-53 |
| Web app (D53) | Gateway tests: only listed files, the strict policy, no markup from text; node tests of the logic; a run in Chrome on Linux at iPhone and iPad size, 27 Dec 2026: pairing, a chat, a card, a note, forgetting the computer, no page errors. Not yet run in Safari, on a real iPhone or iPad, or with speech | FR-54 |
| Screen control (D54) | Tests of every rule, a changed screen, a late yes, limits, approvals over the API and the switch. A private GNOME 50 desktop, 27 Dec 2026: ten tasks by real Claude, nothing risky without a yes; the web app asked, one tap, sent once. The Android card and notification compile and are not yet tried on a phone. Not yet used on a real desktop, with everyday applications or from a real phone | FR-55 |
| Screen control on both systems (D55) | The same check on both: 27 steps on a private GNOME 50 desktop and the Mac's on GitHub's macOS 15, 27 Dec 2026, among them pictures, keys, a password, a terminal, a changed screen and a late stop; it runs on every pull request that touches screen control. Not yet used on the owner's computers | FR-55 |
| Live and the decision model (D56) | Tests of cutting, correcting, repeated and lost messages, a yes that arrives after "stop", odd answers and the private key; both outboxes tested. Real Claude on a private GNOME desktop, words at speaking speed, 27 Dec 2026: the first field was filled while the sentence was still being said, sending asked, and "stop" halted the work in under half a second. Not yet tried by voice on a phone, and the decision model not yet with a real key | FR-56 |
| Grok in squads (D57) | Adapter tests with a fake Grok in a real container: what is shown, a tool it was not given, a missing wall fails the check. Gateway tests: switched on to read only, no chat. Grok 2.0.31 on Linux, 1 Jan 2027: the check passed in about 12 s; a harmless file in Grok's own folder was refused by path, through a link, through `/proc` and by search. A squad of two Claude models, Codex and Grok: four of four answered and were merged in 31 s. A run from the phone is pending | FR-57 |
| Two gateways started together (FR-04, FR-12) | The local secret is written only after the database lock is held, so a second gateway gives up without locking the tray out of the first; the installer waits for the service's gateway before it starts the tray. Gateway unit test, installer test and the scenario `a-second-gateway-changes-nothing`. Found on Ubuntu in the upgrade to 0.7.0-rc4, 2 Jan 2027 | FR-04, FR-12 |
| End-to-end scenarios | 62 YAML scenarios against a real gateway process, one throwaway home each, every answer checked against the contract and every route used; 4 more with real Claude Code passed on Linux, 2 Jan 2027 (`docs/21-end-to-end-tests.md`). They found that the contract did not list the answer to a repeated card or recurring card. The device checklists have not been gone through yet | NFR-02, NFR-03, NFR-10 |
| Run folders in an installed layout | Gateway test: a card's agent can read its own folder and not `data/`. The first version kept review folders in `data/`, where the agent was refused | FR-42, FR-44 |
| Ataria source reports | Engine tests: a missing permission or scope is `needs_you`; an empty statements folder is `skipped`. Found in the owner's daily runs of 21–24 Dec 2026, where all nine jobs ran on schedule from this repository | FR-37 |
| Notes edited elsewhere (D40) | Text, title, tags and own lines survive finishing, reopening and continuing a note; untouched files are written as before. Gateway tests pass |
| Ataria runs that failed or were missed (D41) | Only unsuccessful jobs and those that build on them run again, three tries at most; a missed morning runs with midday; a database of an earlier release opens. Runner tests pass; a live schedule is pending |
| Sign-ins and the WhatsApp bridge in `ataria doctor` | `claude auth status` and `codex login status` are asked, and the bridge address is tried; an expired sign-in fails the check. Setup tests pass |
| Leaving setup | The installer stops, starts nothing, and continues when run again; a package given with `--file` is installed even at the same version. Installer tests pass |
| Tools sheet for `inspect`, `develop` and `desktop` | Fixed lists for confined profiles; `desktop` probe lists MCP servers, tools and skills without sending a prompt; fallback states its reason | FR-23 |
| Ataria board through the gateway: status, today, a past date, ticks, a missing day, an engine that is down, a bad token file, an answer outside the contract | Gateway tests against a fake engine pass: fields outside the contract are dropped, long text is trimmed, a malformed board is `502`, a down engine is `503` retryable, a token file readable by others is refused, nothing reaches the engine before pairing; the owner's prototype engine served a real 149-item board that validated | FR-24, D25 |
| Ataria jobs: order, reports, a failing job, one run at a time, folders, read-only connectors, schedule, catch-up, per-machine settings | Runner, schedule and routine tests with a fake agent pass; a live run with a fictional owner (notes on Claude, personal on Codex, 19 Dec 2026) built a board in 35 s and ignored an instruction planted in a note; real mail, calendar and work connectors pending | FR-31 |
| Ataria digests by WhatsApp and email: once each, retry, unclear result, deny list, areas, old messages, missing encryption | Delivery tests pass; the WhatsApp path was checked against a real, unpaired bridge (refused number, not connected, retry); a real WhatsApp message and a real email pending | FR-32 |
| Ataria setup window | Interview tests pass; the window was driven on a Mac with every question type; check from the packaged tray pending | FR-31 |
| Today sheet on the phone | Board grouping core tests pass (sections, a todo folded into its item, todos under items, orphan todos, order, counts line); device check of ticks pending | FR-24 |
| Ataria dashboard through the gateway: one-time link, session cookie, pages, writes, revocation, the tray's local link, paths outside the web root; a computer paired with the one running Ataria | Gateway tests against a fake engine pass (a code works once and expires, the cookie is `HttpOnly`, `SameSite=Strict`, `Secure` off loopback only, a write without `X-Ataria` is refused, revocation ends the session, `..` and empty segments never reach the engine); desktop tests of pairing, the saved token's mode and local-first choice pass; the owner's engine served the page, script, styles, a 173-item day, past days, months and a note through the branch's gateway | FR-25 |
| FR-33–36 | Board gateway tests with the scripted adapter; adapter card-tool tests; phone card and phrase core tests | Phone board, voice read-back and decision notifications against a computer with the board on; a template's card run by a real agent |
| FR-37 | Ataria health tests with a fake `gh` | A signed-out source on a real computer shows "Needs you" on the dashboard |

## Requirement coverage

| Requirement group | Isolated checks | Integration / release evidence |
| --- | --- | --- |
| FR-01–03 | M1 Android speech and routing | M5, M7 |
| FR-04 | M2 authentication/transport | M5–M7 |
| FR-05–06 | M3 provider/fixture behavior; M4 project validation | M5 first provider; M6 both |
| FR-07, FR-11 | M1 speech interruption; M4 outcome/event contracts | M5–M7 |
| FR-08, FR-15 | M3 session identity; M4 durability/replay | M5–M7 |
| FR-20–23 | Conversation, folder and tool-catalog gateway tests; voice command parser tests | Phone two-turn recall, folder picker and tools sheet on a real computer |
| FR-24 | Ataria gateway tests against a fake engine; board grouping core tests | Phone Today sheet against a real engine; ticks visible in the vault |
| FR-25 | Dashboard gateway tests against a fake engine; desktop pairing tests; installer test of `--no-ataria-runtime` | Phone and the Mac's tray opening the dashboard of the computer that runs Ataria |
| FR-26–30 | Adapter, gateway, desktop and Android core tests for models, tags, restarts, forks, Full access and note sessions | Mac and Pixel: new chat with a model and tags, recap after an interrupted turn, a forked terminal session, the tray switch, a note continued and deleted |
| FR-09–10 | M3 runtime controls; M4 lifecycle/approval fixtures | M6–M7 real adapters |
| FR-12 | Failure cases in M1–M4 | M5–M7 |
| NFR-01–03 | M2 private access; M4 acceptance/deduplication/recovery | M5–M7 |
| NFR-04–06 | Segment timings in M1–M4 | M7 end-to-end latency evidence |
| NFR-07–10 | M1 speech privacy; M3 capabilities/confinement; M4 resource bounds | M6–M7 |
| FR-13–14 | M8 wake detector and acoustic tests: Vosk wake word on the Pixel 9 Pro, 14/15 caught and 0/15 false alarms offline, device scenarios W1–W9 pass ([2026-10-17](validation/2026-10-17-wake-word.md)) | Owner-voice, battery and headset measurements; FR-14 full duplex |

## Deferred capabilities

Multiple Ubuntu hosts, additional users, autonomous schedules, external messaging, unrestricted desktop UI control, guaranteed offline-phone notifications, and cross-provider context handoff need separate requirements. They should reuse the task/authentication contracts rather than be added as special cases in speech handling.
