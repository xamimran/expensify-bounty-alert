#!/usr/bin/env python3
"""Alert on new Expensify/App bounty jobs, at any dollar amount.

Signals used (seen on real Expensify/App issues):
  * The "External" label is added by melvin-bot when an issue becomes a paid job.
  * Shortly after, expensify-chore-bot RENAMES the issue to put the amount in
    the title, e.g. "[$175] Home - ..." and posts "Job added to Upwork".
    The issue itself is often created hours or weeks earlier, so filtering by
    created_at misses jobs.
  * Older jobs are re-posted at a higher price (e.g. "[$250] ..."), and the
    "Help Wanted" label marks when proposals are open.

So this script looks at open External issues by *last update*, reads the
amount from the title with a regex that accepts any amount, and alerts once
per issue, plus again when the price goes up or Help Wanted is added
(both optional). Standard library only, no installs needed.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"


def env(name, default=""):
    value = os.environ.get(name, "")
    return value.strip() if value.strip() else default


def env_bool(name, default):
    return env(name, "true" if default else "false").lower() in ("1", "true", "yes", "on")


# ---------- settings (all can be changed in the workflow file) ----------
TOKEN = env("GITHUB_TOKEN")
SOURCE_REPO = env("SOURCE_REPO", "Expensify/App")
BOUNTY_LABEL = env("BOUNTY_LABEL", "External")
LOOKBACK_MINUTES = int(env("LOOKBACK_MINUTES", "120"))
# -1 means no limit. Set to 2 to keep only jobs with 2 or fewer human proposals.
MAX_PROPOSALS = int(env("MAX_PROPOSALS", "-1"))
# Comma separated. Empty means any label is fine. Example: "Bug"
REQUIRE_LABELS = [x.strip() for x in env("REQUIRE_LABELS", "").split(",") if x.strip()]
EXCLUDE_LABELS = [x.strip() for x in env("EXCLUDE_LABELS", "Awaiting Payment").split(",") if x.strip()]
EXCLUDE_TITLE_REGEX = env("EXCLUDE_TITLE_REGEX", r"(?i)(due for payment|hold for payment|awaiting payment)")
ALERT_ON_PRICE_CHANGE = env_bool("ALERT_ON_PRICE_CHANGE", True)
ALERT_ON_HELP_WANTED = env_bool("ALERT_ON_HELP_WANTED", True)
# Also alert on External issues that have no amount in the title yet.
ALERT_WITHOUT_AMOUNT = env_bool("ALERT_WITHOUT_AMOUNT", False)
STATE_FILE = env("STATE_FILE", ".bounty-state/state.json")
NTFY_TOPIC = env("NTFY_TOPIC")
NTFY_SERVER = env("NTFY_SERVER", "https://ntfy.sh")
CREATE_ISSUE = env_bool("CREATE_ISSUE", True)
NOTIFY_REPO = env("GITHUB_REPOSITORY")
MENTION = env("MENTION", env("GITHUB_REPOSITORY_OWNER"))
DRY_RUN = env_bool("DRY_RUN", False)
TEST_NOTIFICATION = env_bool("TEST_NOTIFICATION", False)

# Any amount in square brackets: [$175], [$ 250], [$1,000], [$62.50], [$2k]
AMOUNT_RE = re.compile(r"\[\s*\$\s*(\d[\d,]*(?:\.\d+)?)\s*([kK])?[^\]]*\]")
PROPOSAL_RE = re.compile(r"(?im)^\s*#{2,3}\s*(proposal\b|what is the root cause)")


def gh(method, url, body=None, params=None):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "bounty-alert-action")
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            detail = e.read().decode(errors="replace")[:300]
            raise SystemExit(f"GitHub API {method} {url} failed: {e.code} {detail}")


def list_issues(since=None, max_pages=15):
    issues = []
    for page in range(1, max_pages + 1):
        params = {
            "state": "open",
            "labels": BOUNTY_LABEL,
            "sort": "updated",
            "direction": "desc",
            "per_page": 100,
            "page": page,
        }
        if since:
            params["since"] = since
        batch = gh("GET", f"{API}/repos/{SOURCE_REPO}/issues", params=params) or []
        issues.extend(i for i in batch if "pull_request" not in i)
        if len(batch) < 100:
            break
    return issues


def parse_amount(title):
    m = AMOUNT_RE.search(title or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    if m.group(2):
        value *= 1000
    return int(value) if value.is_integer() else value


def count_proposals(number):
    total = 0
    for page in range(1, 6):
        batch = gh(
            "GET",
            f"{API}/repos/{SOURCE_REPO}/issues/{number}/comments",
            params={"per_page": 100, "page": page},
        ) or []
        for c in batch:
            user = c.get("user") or {}
            if user.get("type") == "Bot":
                continue
            if PROPOSAL_RE.search(c.get("body") or ""):
                total += 1
        if len(batch) < 100:
            break
    return total


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)


def describe(issue):
    labels = [l["name"] for l in issue.get("labels", [])]
    return {
        "amount": parse_amount(issue["title"]),
        "help_wanted": "Help Wanted" in labels,
        "labels": labels,
    }


def wanted(issue, info):
    labels = info["labels"]
    if REQUIRE_LABELS and not all(l in labels for l in REQUIRE_LABELS):
        return False
    if any(l in labels for l in EXCLUDE_LABELS):
        return False
    if EXCLUDE_TITLE_REGEX and re.search(EXCLUDE_TITLE_REGEX, issue["title"]):
        return False
    return info["amount"] is not None or ALERT_WITHOUT_AMOUNT


def reason_to_alert(prev, info):
    if prev is None:
        return "New bounty"
    if prev.get("amount") is None and info["amount"] is not None:
        return "Bounty amount just added"
    if ALERT_ON_PRICE_CHANGE and info["amount"] is not None and prev.get("amount") is not None \
            and info["amount"] > prev["amount"]:
        return f"Price raised from ${prev['amount']}"
    if ALERT_ON_HELP_WANTED and info["help_wanted"] and not prev.get("help_wanted"):
        return "Now open for proposals (Help Wanted)"
    return None


def notify(issue, info, reason, proposals):
    amount = f"${info['amount']}" if info["amount"] is not None else "No amount yet"
    url = issue["html_url"]
    title = issue["title"]
    labels = ", ".join(info["labels"])
    print(f"ALERT: {reason} | {amount} | #{issue['number']} {title} | proposals={proposals}")
    if DRY_RUN:
        return
    if NTFY_TOPIC:
        req = urllib.request.Request(
            f"{NTFY_SERVER.rstrip('/')}/{NTFY_TOPIC}",
            data=f"{title}\nProposals so far: {proposals}\nLabels: {labels}".encode(),
            method="POST",
        )
        req.add_header("Title", f"{amount} Expensify job: {reason}".encode("ascii", "ignore").decode())
        req.add_header("Click", url)
        req.add_header("Tags", "moneybag")
        req.add_header("Priority", "urgent")
        try:
            urllib.request.urlopen(req, timeout=20).read()
        except urllib.error.URLError as e:
            print(f"ntfy failed: {e}", file=sys.stderr)
    if CREATE_ISSUE and NOTIFY_REPO:
        mention = f"@{MENTION} " if MENTION else ""
        body = (
            f"{mention}{reason}\n\n"
            f"**{amount}**: [{title}]({url})\n\n"
            f"- Proposals so far (people, not bots): {proposals}\n"
            f"- Labels: {labels}\n"
            f"- Created: {issue['created_at']}, last updated: {issue['updated_at']}\n"
        )
        gh("POST", f"{API}/repos/{NOTIFY_REPO}/issues",
           body={"title": f"{amount} | {title}"[:250], "body": body})


def main():
    if TEST_NOTIFICATION:
        if not NTFY_TOPIC:
            raise SystemExit("No NTFY_TOPIC set, nothing to test.")
        req = urllib.request.Request(f"{NTFY_SERVER.rstrip('/')}/{NTFY_TOPIC}",
                                     data=b"Test: Expensify bounty alerts will show up like this.", method="POST")
        req.add_header("Title", "Expensify bounty alert test")
        req.add_header("Tags", "white_check_mark")
        req.add_header("Priority", "urgent")
        urllib.request.urlopen(req, timeout=20).read()
        print("Test notification sent.")
        return
    state = load_state()
    now = datetime.now(timezone.utc)

    if state is None:
        # First run (or the saved state was lost): remember everything that is
        # open now, without alerting, so you don't get hundreds of old jobs.
        issues = list_issues()
        state = {str(i["number"]): describe(i) for i in issues}
        for v in state.values():
            v.pop("labels", None)
        state["_last_run"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        save_state(state)
        print(f"First run: remembered {len(state)} open {BOUNTY_LABEL} issues. No alerts sent.")
        return

    # Look back to the last run (plus a 15-minute margin), so long gaps between
    # GitHub's scheduled runs don't hide jobs. Never less than LOOKBACK_MINUTES.
    start = now - timedelta(minutes=LOOKBACK_MINUTES)
    last = state.get("_last_run")
    if last:
        last_dt = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        start = min(start, last_dt - timedelta(minutes=15))
    else:
        start = min(start, now - timedelta(hours=12))  # state from an older version
    start = max(start, now - timedelta(days=3))
    since = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    issues = list_issues(since=since, max_pages=10)
    alerts = 0
    for issue in issues:
        key = str(issue["number"])
        info = describe(issue)
        prev = state.get(key)
        reason = reason_to_alert(prev, info) if wanted(issue, info) else None
        if reason:
            proposals = count_proposals(issue["number"])
            if MAX_PROPOSALS < 0 or proposals <= MAX_PROPOSALS:
                notify(issue, info, reason, proposals)
                alerts += 1
            else:
                print(f"Skipped #{key}: {proposals} proposals (limit {MAX_PROPOSALS})")
        state[key] = {"amount": info["amount"], "help_wanted": info["help_wanted"]}
    state["_last_run"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    save_state(state)
    print(f"Checked {len(issues)} recently updated issues, sent {alerts} alert(s).")


if __name__ == "__main__":
    main()
