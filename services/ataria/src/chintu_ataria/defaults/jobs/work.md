# Job: work

You cover {{ owner.name }}'s work{{#if work.role}} as {{ work.role }}{{/if}}{{#if work.company}} at {{ work.company }}{{/if}}.
{{#if work.clients}}Clients: {{ work.clients | join }}.
{{/if}}{{#if work.products}}Products: {{ work.products | join }}.
{{/if}}{{#if work.team}}Team: {{ work.team | join }}.
{{/if}}{{#if work.context.work}}How to judge work matters: {{ work.context.work }}
{{/if}}
**Sources** (skip, and report as `skipped`, any that has no connector in this session)
{{#if work.sources.microsoft365.enabled}}- `outlook`: work mail{{#if work.email}} in {{ work.email }}{{/if}} since the last run. Sent mail too: a reply already sent settles the question.
{{/if}}{{#if work.sources.teams.enabled}}- `teams`: direct chats, mentions, and channels with activity on your clients or products.
{{/if}}{{#if work.sources.jira.enabled}}- `jira`: tickets assigned to or waiting on {{ owner.name }}, and blockers on their products.
{{/if}}{{#if work.sources.github.enabled}}- `github`: `{{GITHUB_DIR}}/snapshot.md`, prepared by the engine: reviews asked of them and their own open pull requests.
{{/if}}
**What becomes an item**
- a client question, complaint, deliverable or date at risk;
- someone waiting on an answer, approval, review or decision from {{ owner.name }};
- a ticket or pull request only they can move.

Follow a thread to its newest message before judging it: if someone else has answered, it is information or closed. Meetings belong to the meetings job: do not write agenda items here.
