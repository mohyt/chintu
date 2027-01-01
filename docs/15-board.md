# The board: cards, labels, templates and decisions

Design v0.1 · 21 December 2026 · Decision D44 · Status: phase 1 built; several cards at once; drafts, triggers, bills, Ataria jobs and phone notices of phase 2 built; the coding pair of phase 3 built; off by default

Chintu answers questions in conversations, and Ataria writes a daily board of what it found. Neither gives agents work that runs on its own and comes back for a decision. The board does: every piece of agent work outside a conversation is a **card**. The owner can see each card, assign it and stop it, and decides what leaves their hands.

The owner uses Chintu in three ways, and the board serves all three:

- **Ask.** A voice or chat turn is a conversation. Its answer comes back in the chat, and nothing lands on the board unless the owner's words ask for it.
- **Glance.** The board on the phone, or the dashboard on a computer, shows what agents did, what they prepared and what waits for the owner.
- **Decide.** Anything that leaves the owner's hands (sending, posting, approving, filing, merging) comes to the phone as a decision to approve or deny. It keeps coming until the owner trusts that kind of action to run without asking.

## Rules

1. **No card, no work.** Agents run outside a conversation only from a card. A card has exactly one label, and records where it came from: the owner, a recurring template, a trigger, an agent's child card, or a conversation.
2. **Assigning is explicit.** An agent claims a card only when "assign to agent" is ticked by the owner, a template or a rule. An unticked card is the owner's own to-do. Every tick and untick is in the card's history.
3. **A conversation stays a conversation.** Fixed phrases on the phone ("add a card…", "create a task…", "remind me to…") and one tool inside a chat, `create_card`, put a card on the board. Chintu reads the card back and waits for a yes. A card from a chat waits in *Waiting on you* until the owner approves it.
4. **One decision mechanism.** Proposed cards, results to accept and, later, screen-control steps are all decisions. Each kind has a policy: whether it expires, whether the phone must be unlocked to approve, and single use. **No timeout ever approves.** An unanswered decision waits, and it leads the next morning's board.
5. **Off by default.** With `board.enabled` off, the board routes answer `404 board_disabled`, the phone shows nothing new, and Chintu behaves as 0.7.0.
6. **Personal values are configuration.** Labels are defined in code. What fills them (repository choices, skills to use, extra instructions) comes from `config/labels.json` in the Chintu folder, and never from the repository.

## Columns

| Column | Meaning |
| --- | --- |
| Backlog | Not started. Ticked cards are claimed in turn |
| Claimed, Running | An agent has it; Running has a gateway task |
| Review | The agent's result waits for the owner (labels with review) |
| Waiting on you | A decision on the card is pending |
| Done, Failed | Finished; Failed keeps the reason in the history |

## Labels in phase 1

| Label | Who does it | Profile | Fields | Result |
| --- | --- | --- | --- | --- |
| `task` | The owner or an agent | inspect | — | Done |
| `code-review` | Agent | inspect | `repos` (picked from configured choices) | Review: findings wait for the owner; nothing is posted to a pull request and nothing is approved there |
| `invest` | Agent | inspect | `tickers` | Review: evidence with a source for every figure; never a trade and never a tip |

`inspect` has only file-reading tools, so the gateway gives these two labels what they need and nothing more:

- **`code-review`** runs in a private folder of its own, `board/` in the Chintu folder; `data/` is closed to every agent. Before the run the gateway fetches each repository's open pull requests, or its latest five commits when it has none, with the owner's `gh` login: at most 10 repositories, 10 changes each, 200,000 characters a diff. The agent reads only that folder and has no network. It sees the diffs, not the rest of the code. The folder is deleted when the run ends. `repos` takes GitHub names, `owner/name`. If nothing could be read, the card fails with the reason and no agent starts.
- **`invest`** gets web search and public `https` pages instead of files: no workspace, notes, connectors or Chintu tools, and no address on the owner's own network. With nothing private in the run, a page that tries to give it orders has nothing to take.

## Drafts (phase 2, first part)

| Label | Who does it | Profile | Fields | Result |
| --- | --- | --- | --- | --- |
| `reply` | Agent | inspect | `message` (pasted), `points`, `tone` | Review: the text of the reply, to copy or share |
| `post` | Agent | inspect | `about`, `place` | Review: the text of the post, to copy or share |

Neither label has a tool that sends or publishes: the owner copies the draft. The pasted message is quoted material, and the prompt says so. **Ask for changes** on a card in Review sends the result back with a note and ticks the card again; the next run reads the note and the last result.

Later phases add labels that can act outside the board (`z-approval`, `code`, `expense`, `travel`, `reels`), and let `reply` and `post` send. Each one brings its own gates and exact-name write tools.

## Coding cards (phase 3, first part)

A `code` card names one repository and what to change. Two agents work on it in turn, each on its own model:

1. **Write.** An agent changes a copy of the repository's last commit and runs what tests it can. Uncommitted work is not in the copy.
2. **Review.** A second agent, read-only and on another model, reads the change and the code around it. Its first line is a verdict; anything but a clear approval counts as "changes".
3. **Correct, once.** The first agent corrects, and the reviewer looks again.
4. **Decide.** The owner sees the answer, the files, the review and the start of the diff, also when the reviewer still objects. Accepting needs an unlocked phone. **Ask for changes** starts again from the same copy.

An accepted change becomes one new branch, `chintu/<card>`, in the owner's repository. The owner's files, index and current branch stay as they are, and nothing is merged. Nothing is pushed either, unless pull requests are on.

**Draft pull requests.** Run `chintu-desktop github on`. Chintu then uses the `gh` sign-in of this computer, in every GitHub repository where you may push. The agents have no internet and never see that sign-in: only the gateway pushes the card's branch and opens the draft, in your name. To let a bot with narrower rights do it, `chintu-desktop github on --app` explains how to make a GitHub App of your own. From then on the question on the phone says that accepting also opens a draft pull request, and in which repository. It holds the card's title and the agent's answer, so anyone who can see that repository can read them. A change is sent only when it starts from a commit that is already in the default branch on GitHub; otherwise your own unpushed commits would go with it. If GitHub refuses, the branch is still in your repository and the card says why. A change accepted by trust stays a local branch. `chintu-desktop github off` turns it off.

- `repo` offers the git repositories found up to three folders deep in the workspaces that allow both read-only and read-and-write work. `choices` in `labels.json` can narrow the list, and `"models": ["writer", "reviewer"]` chooses who works: a model's name, or `codex` for Codex's own default. Without a choice the main agent writes, and Codex reviews when it is on; otherwise the main agent's next model does.
- **Only the gateway runs git.** The agent gets plain files without `.git`, commands run in the same sandbox as any read-and-write task, and there is no internet. A `.git` the agent leaves behind is removed unread, and the owner's git hooks do not run.
- The copy has no installed dependencies, so some tests cannot run there.
- Within a card one agent works at a time; several cards run at once (see [Behaviour](#behaviour-worth-knowing)). Two cards on one repository each start from its last commit, so their branches may conflict when you merge them.
- Squads across computers, a bot that opens pull requests, budgets and the trust ladder are not built.

**Grok in a squad.** On Linux, `chintu-desktop grok on` lets Grok answer beside Claude and Codex (D57). It only reads, in a container that shows it one folder, and it never holds a chat.

## Triggers

A trigger is a rule of the owner's that makes a card from what Ataria found. The rules are in `config/labels.json`, beside the labels' own values:

```json
{"labels": {}, "triggers": [
  {"id": "bills", "label": "bill", "lanes": ["finance", "ledger"], "words": ["due", "invoice"]},
  {"id": "mail", "label": "reply", "lanes": ["work"], "priorities": ["P0", "P1"], "assign_to_agent": true}]}
```

- Every five minutes the gateway reads today's Ataria board. The first rule that matches an open item makes its card, and an item never makes a second one. Without rules, it does not read the board.
- A rule matches on the job that wrote the item, its priority and whole words. A rule makes at most 10 cards a day.
- An item's words come from mail and chats other people wrote. They are quoted on the card, and only a `reply` card may be ticked for an agent by a rule: its agent only reads and drafts. `task` and `bill` cards from a rule are the owner's own to-dos until the owner ticks them.
- A `reply` card from a rule holds what Ataria wrote about the message, not the message itself.
- `bill` has the fields `payee`, `amount` and `details`. It cannot go to an agent, and nothing in Chintu pays it.

## Templates

A template makes a card on a schedule: times on chosen days, or every N minutes (15 at least), in the owner's timezone. If the template's previous card is not yet done or failed, the next one is skipped. A paused template makes nothing.

## What reaches the phone

Everything comes as a notification from the Chintu app. The board has no other channel.

| What happened | Notification |
| --- | --- |
| A result, a draft, a code change or a proposed card waits | A decision, with Approve and Deny |
| A card finished without needing an answer | "Done", with the answer |
| A card failed | "Failed", with the reason |
| The owner's rules made cards | One line with their titles |

The last three are notices (`GET /api/v1/notices`): nothing to answer, and the newest 500 are kept. A phone that asks for the first time starts from now. The lock screen shows only that there is news. With the app closed the phone looks every 15 minutes, as for decisions.

## Ataria's jobs on the board

An `ataria` card names one or more of Ataria's jobs in `jobs`, such as `news`. Ataria runs them now, confined exactly as on its schedule, and rebuilds its board without sending a digest. The card ends in Done with each job's result and any sign-in that waits on the owner, or in Failed. A template of such cards runs jobs at the owner's own times.

- Ataria's own schedule is unchanged and stays on until the owner sets `schedule.enabled` to false. Leaving both on runs a job twice.
- One such card runs at a time, beside the agent's card. If the schedule is running, the card waits.
- A card moved away while its jobs run does not stop them. If Ataria restarts, the card fails and the jobs are not repeated.

## How a card runs

The gateway claims a ticked card and runs it as an ordinary task, through the same queue, adapters, confinement and limits as a phone request. Its prompt is built from the label's instruction, the owner's extra instructions and the card's title and fields. When the task finishes, the card moves to Review with an `accept_result` decision, or straight to Done for labels without review. If the task fails, is cancelled or is interrupted, the card moves to Failed. A card in flight survives a restart and is never run twice.

## Squads

An **Ask a squad** card puts one question to up to four agents. They answer separately and only read; then the main agent merges the answers and says where they differ. The card keeps what each one said. Without a choice, each agent on each computer is asked once, then further models up to four.

To let the agents of another computer join:

1. On that computer: `chintu-desktop pairing-code`.
2. On the board's computer: `chintu-desktop helper add Mac`, and paste the code. Restart Chintu.

- A helper that is asleep is left out, and the card says so. One that falls asleep while working is given up after ten minutes. One answer is enough.
- A helper's agents read the first workspace that computer offers for reading, so they see **its** files, not the board computer's.
- There the question runs like one from a phone: that computer's own chat waits until it is done.
- The pairing lets the board's computer do there what a paired phone can. `chintu-desktop helper remove Mac` ends it on both sides, `helper list` shows who answers now.
- A squad uses one run per member and one for the merge; those on a helper do not count towards the board's daily limit.

## Limits, trust and picks

- **Limits.** Cards may start 40 agent runs a day; `"runs_per_day"` and `"tokens_per_day"` in the `board` block of `chintu.json` change that. A coding card takes two to four runs. When the limit is reached, no new card starts until tomorrow and the phone says so once. A card already started finishes, so a day can end a little above the limit. The owner's own chats never count and never wait. There is no limit in money: on a subscription a run has no price, and an agent reports its cost only afterwards.
- **Statistics.** **Cards → Agents** shows runs, results, tokens and how many results were accepted, for each agent. A number an agent did not report is shown as not reported. The cost is the agent's own estimate at API prices, not a bill.
- **Trust.** After ten accepted results in a row from one agent on one label, the board asks whether to stop asking; saying yes needs an unlocked phone. Results then go straight to Done with a notification. One result sent back, moved back to the backlog or failed ends it, and the count starts from zero. **Ask me again** ends it at once. A trusted coding change becomes a branch without asking only when the reviewer approved it, it is at most 400 changed lines, and it touches no build, release, dependency, agent-instruction or permission file.
- **Skills and connectors.** Task, reply and post cards offer what Claude Code reports on this computer. The run gets the picked skills, and of each picked connector the tools that its server marks as read-only. That mark is the connector's own claim. A tool that can change something is given only when its exact name is in `"write_tools": ["mcp__server__tool"]` for that label in `labels.json`. A card with web access can have neither, because a page could ask the agent to send out what a connector holds. If a picked connector is gone when the card runs, the card fails and says so.

## Configuration

The board is a block in the gateway's configuration (`config/chintu.json`):

```json
"board": {"enabled": true, "timezone": "Area/City", "project_id": "<a registered project>", "parallel": 2}
```

Every key is optional. The board is off by default. Without `timezone` it uses the computer's timezone, and without `project_id` it uses the first project that allows the label's profile. `parallel` is how many cards agents work on at once, 1 to 4; without it, 2. With the board on, the gateway also gives the chat agent its `create_card` tool.

The owner's values for the labels live in `config/labels.json` in the Chintu folder. The gateway reads the file each time it needs it, so an edit needs no restart. A missing or broken file means no choices and no extra instructions.

```json
{"labels": {"code-review": {"choices": {"repos": ["org/repo"]}, "skills": ["review-skill"], "instructions": "…"}}}
```

## Behaviour worth knowing

- **Cards run beside your chats.** Up to `parallel` cards run at once, and a chat never waits for them. That is safe because a card's agent only reads, or writes in a folder of its own. Tasks from the phone still run one at a time. Each running card is a whole agent and uses your plan accordingly.
- **An interrupted card does not block your workspace**, because it wrote nothing there. An interrupted chat task still does, and new cards then wait until you have checked it.
- When the queue is full, a claimed card waits and is tried again. A card you move back while it runs starts again only after its last run has stopped.
- **Card runs are tasks owned by the board.** They stay out of the phone's task list, but any paired phone can open or cancel one by its ID. Moving a claimed or running card to the backlog or to done stops its run. A card's column cannot change while a decision on it is pending (`409 decision_pending`).
- **Restarts.** A claimed card submits again with the same key, so its task is never run twice. A card that was running is marked failed, because its task was interrupted. Cards in the backlog or waiting, and pending decisions, stay as they were.
- **Decisions.**
  - Denying a proposed card moves it to done, with the note in its history.
  - Denying a result moves the card back to the backlog, unticked.
  - An `invest` result can be accepted only on an unlocked phone.
  - Errors: `needs_unlock`, `decision_answered`, `decision_expired`, `stale_card_version`, `stale_template_version`.
- **Limits.** A chat task can propose at most 20 cards, and the board holds at most 100 templates. A card proposed by a card's own run becomes its child, with the source `agent`.
- **The phone.** The 📋 button appears only when the computer's board is on. The phone checks for decisions in three places:
  - every 30 seconds while the app is open or a task is being watched;
  - every 15 minutes in the background with the app closed, the most often Android allows a periodic job;
  - after each finished turn.

  New decisions arrive as one grouped notification. On the lock screen it shows only "Chintu needs a decision". When a decision needs an unlocked phone, its Approve button opens the app.

## Phases

1. **Foundation** (this document): cards, labels, templates, conversation to card, decisions, phone notifications, and "needs you" for missing sign-ins in Ataria. The first labels are `code-review` and `invest`.
2. **Drafts:** replies to mail and Teams as drafts on the card, triggers, the catalog of skills and MCP servers, write tools granted by exact name, Ataria's jobs as templates, bills, and rule-based approvals in the expense tool.
3. **Squad:** an autonomous level confined to its sandbox, a worktree per repository, a GitHub App, review by a different model, merge guards, the trust ladder, budgets. Squads of up to four agents on different models run on the always-on computer and on a laptop while it is awake.
4. **More agents:** more agent adapters behind the same run, stream and stop interface, per-agent statistics, and handing a terminal session to the phone.
5. **Acting for the owner:** expenses, travel, short videos with publishing, and screen control as a fallback.
