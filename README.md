# Expensify bounty alert

Checks Expensify/App every 5 minutes and alerts you only when there is something new:

- a new job (issue gets the **External** label with a `[$amount]` title, any amount)
- an amount added to an External issue that had none
- a price raise on a job you already saw (for example $175 to $250)
- the **Help Wanted** label added (proposals open)

Nothing is sent when nothing changed. Each issue alerts once per change.

## Why your old routine missed jobs

The old filter kept only issues **created** in the last ~70 minutes. On Expensify/App the
amount is added later: the issue is opened first, then melvin-bot adds External and
expensify-chore-bot renames it to `[$175] ...` and posts the Upwork job. Re-posted jobs
at higher prices (like the $250 ones) were created weeks ago. This version looks at
issues by **last update**, so it sees those changes.

## Setup (about 5 minutes)

1. Use a **public** repo of yours (Actions minutes are free there; a 5-minute schedule
   uses roughly 8,600 minutes a month, far over a private repo's free 2,000).
2. Copy both files into it, keeping the paths:
   - `.github/workflows/expensify-bounty-alert.yml`
   - `scripts/check_bounties.py`
3. Commit and push to the default branch.
4. Go to **Actions**, open "Expensify bounty alert", press **Run workflow** once.
   The first run quietly remembers every open job and sends no alerts.
5. Phone alerts, pick one or both:
   - **GitHub issue (default):** each alert opens an issue in your repo and mentions you,
     so the GitHub app and email notify you. Make sure you're watching the repo.
   - **Desktop notifications (set up):** the workflow sends each alert to the ntfy topic
     `exp-bounty-dd3953c2dcada8a2`. Subscribe to it in the ntfy app or at ntfy.sh/app in your
     browser and allow notifications. To check it works, run the workflow with
     "Only send a test notification" ticked. To use a private topic instead, add a secret named
     `NTFY_TOPIC` with another name.
   - **ntfy (optional, free):** install the ntfy app, subscribe to a long random topic name
     (anyone who knows the name can read it), then add it as a repo secret named
     `NTFY_TOPIC` (Settings > Secrets and variables > Actions). To use only ntfy, set
     `CREATE_ISSUE: "false"` in the workflow.

## Settings (in the workflow file)

| Setting | Default | Meaning |
|---|---|---|
| `MAX_PROPOSALS` | `-1` | No limit. Set `2` to alert only on jobs with 2 or fewer human proposals. |
| `REQUIRE_LABELS` | empty | Set `Bug` to ignore non-bug jobs. |
| `ALERT_ON_PRICE_CHANGE` | `true` | Alert when a job's price goes up. |
| `ALERT_ON_HELP_WANTED` | `true` | Alert when Help Wanted is added. |
| `LOOKBACK_MINUTES` | `120` | How far back each run looks. Keep it well above the real gap between runs. |

## Good to know

- GitHub often starts scheduled runs late, so "every 5 minutes" usually lands every
  5 to 15 minutes, and more at busy times. There's no way to force exact timing.
- GitHub turns off schedules in public repos after 60 days with no commits. Any commit
  (or re-enabling in the Actions tab) turns it back on.
- Alert issues in a public repo are visible to anyone. Use ntfy if you'd rather not.
- If the saved state is ever lost, the next run re-learns quietly (no flood of alerts).
