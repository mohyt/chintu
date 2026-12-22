## Core rules (every lane)

### Stable ids
An id names the matter, not the message, so the next run finds the same file. Use letters, digits, `.`, `_` and `-`.

| Matter | id |
| --- | --- |
| Jira ticket | `jira-<KEY>` |
| Pull request | `pr-<repo>-<number>` |
| Mail thread | `mail-<short topic>-<YYYYMMDD of its first message>` |
| Chat thread | `chat-<short topic>-<YYYYMMDD>` |
| Meeting | `meeting-<short title>-<YYYYMMDD>` |
| Bill, refund or payment | `bill-<payee>-<YYYYMM>` |
| School or family matter | `home-<short topic>-<YYYYMMDD>` |
| Dictated note | `note-<note id>` |
| News story | `news-<short topic>-<YYYYMMDD>` |
| Anything else | `<area>-<short topic>-<YYYYMMDD>` |

### Done and reopened
- A tick for `{{LANE}}.<id>` means the owner finished it. Do not create it again or chase it.
- Reopen only when something new happened after `done_at`: rewrite the item with a new `updated_at` and say in the body what changed.
- Do not touch `updated_at` when nothing changed.

### Every run
1. Read the open items and todos in `{{LANE_DIR}}` and the ticks first.
2. Read your sources since `{{LAST_OK}}` (the last three days when that is `never`).
3. Update what exists, then add what is new, then close what is settled.
4. If a source fails, keep its existing items as they are and report the source in `sources_health` (`needs_you` with an `action` when only a sign-in is missing). Never close an item because its source could not be read.
5. A folder given as "(not available today)" is a source the owner does not use: report it as `skipped`, not as failed.
6. Never guess a due date, an amount or a person. Leave the field out and say what is unknown.

### Month close
On the first run of a month, if `{{LAST_MONTH_DIR}}/summary.md` does not exist and that folder does, write it: `type: Monthly Summary`, `title`, `month`, `whatsapp` (at most five short lines, no amounts and no family names), then a body of what was finished, what is still open and what repeated.
