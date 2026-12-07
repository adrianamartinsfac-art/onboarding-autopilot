"""Demo reset: wipes every class the bot made (sheets, calendar events, channels archived), all
Jira tickets in KAN, the local test data, and the bot's DMs to the trainer from the last N hours.
Keeps the decks, guidelines, Trainer's Guide and code. Zoom meetings stay (no delete permission).

Run:  .venv/bin/python demo_reset.py [hours_of_DMs=3]
"""
import sys
import time
from pathlib import Path

import requests

import calendar_invites as ci
import google_sheets as gs

HERE = Path(__file__).resolve().parent
TRAINER = "U0CGYQKQQHF"
env = {k: v.strip() for k, v in (l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)}
H = {"Authorization": "Bearer " + env["SLACK_BOT_TOKEN"]}
hours = float(sys.argv[1]) if len(sys.argv) > 1 else 3

reg = gs._registry()
_, drive = gs._services()
cal = ci._cal()
chans = {c["name"]: c["id"] for c in requests.get("https://slack.com/api/conversations.list", headers=H, params={
    "types": "public_channel", "limit": 200, "exclude_archived": True}).json()["channels"]}
for key, e in list(reg.get("classes", {}).items()):
    for ev in e.get("calendar", {}).values():
        try:
            cal.events().delete(calendarId="primary", eventId=ev, sendUpdates="all").execute()
        except Exception:
            pass
    try:
        drive.files().delete(fileId=e["id"]).execute()
    except Exception:
        pass
    if key in chans:
        requests.post("https://slack.com/api/conversations.archive", headers=H, json={"channel": chans[key]})
    print("class removed:", key)
reg["classes"] = {}
gs._save_registry(reg)

auth, site = (env["JIRA_EMAIL"], env["JIRA_TOKEN"]), env["JIRA_SITE"]
issues = requests.post(f"https://{site}/rest/api/3/search/jql", auth=auth,
                       json={"jql": "project=KAN", "maxResults": 100, "fields": ["key"]}).json().get("issues", [])
for i in issues:
    requests.delete(f"https://{site}/rest/api/3/issue/{i['key']}", auth=auth)
print("jira tickets deleted:", len(issues))

dm = requests.post("https://slack.com/api/conversations.open", headers=H, json={"users": TRAINER}).json()["channel"]["id"]
msgs = requests.get("https://slack.com/api/conversations.history", headers=H, params={
    "channel": dm, "oldest": f"{time.time() - hours * 3600:.6f}", "limit": 200}).json().get("messages", [])
n = sum(bool(requests.post("https://slack.com/api/chat.delete", headers=H, json={"channel": dm, "ts": m["ts"]}).json().get("ok"))
        for m in msgs if m.get("bot_id"))
print("bot DMs deleted:", n)

for f in ("trainee_tracker.csv", "confirmations.json", "welcome.json", "tips_sent.json"):
    p = HERE / "data" / f
    if p.exists():
        p.unlink()
print("local test data cleared. Done.")
