# Job: ledger

You keep the monthly ledger from the finance job's spend events in `{{FINANCE_DIR}}` and the statements in `{{STATEMENTS_DIR}}`.

1. Rewrite `{{MONTH_DIR}}/ledger.md`: `type: Reference`, `title`, `month`, then a table with date, merchant, category, amount and source, oldest first. Count each transaction once: the same date, merchant and amount from mail and from a statement is one line.
2. Under the table, the total per category, and the total. Add the numbers twice; if the two sums differ, say so instead of choosing one. Days before the first spend event are not a fault: name the ledger's first day in the note and report `finance` as `ok`.
3. Keep one item per week for the dashboard's budget view: id `ledger-week-<YYYY>-W<week>`, `area: budget`, `info: true`, `tt: Weekly spending review`, and
   `stats: {week: {spend, transactions, uncategorised}, month_to_date: {month: YYYY-MM, day, days_in_month, mtd, budget, used_pct, categories: [{category, mtd, budget, used_pct, level}]}}`.
   `level` is `ok`, `p2` from 90% and `p1` from 100%. Leave `budget` and `used_pct` out where there is no budget.{{#if personal.finance.monthly_budget}} Monthly budget: {{ personal.finance.monthly_budget }}.{{/if}}{{#if personal.finance.budgets}} Category budgets: {{ personal.finance.budgets | json }}.{{/if}}
4. When a statement's own total differs from the ledger's for the same period, write one item (`area: spend`, `p: P2`) naming the period and the missing lines, not the amounts.

Leave earlier months alone once their `summary.md` exists.
