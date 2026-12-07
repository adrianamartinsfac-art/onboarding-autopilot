"""F4 Welcome email: the Trainer's Guide template, filled in and sent from the trainer's Gmail.

/new-hire → the trainer gets a preview DM: [📧 Send now] or it goes by itself on the Friday before
the start date at 10:00 (Lisbon), as the checklist says. Start too close for that Friday? Sent today.
Permission: gmail.send (send only: the bot can't read the mailbox). State: data/welcome.json.
"""

import base64
import csv
import datetime
import json
import logging
import secrets
import threading
import time
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import google_sheets as gs

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE.parent / "content" / "trainers-guide" / "09-trainer-templates.csv"
STATE = HERE / "data" / "welcome.json"
SLACK_URL = "https://nimbohqworkspace.slack.com"
TZ = ZoneInfo("Europe/Lisbon")
SEND_AT = datetime.time(10, 0)
log = logging.getLogger("welcome")
_lock = threading.Lock()


def _load() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def _save(d: dict) -> None:
    STATE.write_text(json.dumps(d, indent=2))
    STATE.chmod(0o600)


def draft(h: dict) -> tuple[str, str]:
    """h: name, email, start (date), trainer, supervisor, buddy, schedule, zoom. Returns (subject, body)."""
    text = next(r["Text (copy this)"] for r in csv.DictReader(TEMPLATES.open(newline=""))
                if r["Template"] == "Welcome email")
    days = gs.training_days(h["start"])
    for k, v in {" [1 line about them + photo]": "", "[Trainer name]": h["trainer"], "[Name]": h["name"].split()[0],
                 "[Start date]": h["start"].strftime("%A %d %B %Y").replace(" 0", " "),
                 "[Day 10 date]": days[9].strftime("%A %d %B %Y").replace(" 0", " "),
                 "[video link / office address]": h["zoom"] or "the video link in your calendar invite",
                 "[Morning / Day / Late]": h["schedule"], "[Supervisor]": h["supervisor"], "[Buddy]": h["buddy"],
                 "[Slack invite link]": SLACK_URL, "[work email]": h["email"]}.items():
        text = text.replace(k, v)
    first, _, body = text.partition("\n")
    return first.replace("Subject:", "").strip(), body.strip()


def send_on(start: datetime.date) -> datetime.date:
    friday = start - datetime.timedelta(days=(start.weekday() - 4) % 7 or 7)
    return max(friday, datetime.date.today())


def _send(to: str, subject: str, body: str) -> str:
    msg = MIMEText(body, "plain", "utf-8")
    msg["To"], msg["Subject"] = to, subject
    creds = Credentials.from_authorized_user_info(json.loads(gs.TOKEN.read_text()))
    gm = build("gmail", "v1", credentials=creds, cache_discovery=False)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    return gm.users().messages().send(userId="me", body={"raw": raw}).execute()["id"]


def prepare(client, *, trainer: str, hire: dict) -> None:
    subject, body = draft(hire)
    rid, when = secrets.token_hex(4), send_on(hire["start"])
    with _lock:
        d = _load()
        d[rid] = {"to": hire["email"], "name": hire["name"], "subject": subject, "body": body,
                  "send_on": when.isoformat(), "trainer": trainer, "status": "scheduled"}
        _save(d)
    preview = "\n".join(body.splitlines()[:6])
    text = (f"📧 *Welcome email for {hire['name']}* is ready. It goes by itself on "
            f"*{when:%a %d %b} at 10:00*, or send it now.\n*Subject:* {subject}\n>>> {preview}\n…")
    client.chat_postMessage(channel=trainer, text=text, blocks=[
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {"type": "actions", "elements": [{"type": "button", "style": "primary", "action_id": "welcome_send",
                                          "value": rid, "text": {"type": "plain_text", "text": "📧 Send now"}}]}])


def _deliver(rid: str, client=None, channel=None, ts=None) -> bool:
    with _lock:
        d = _load()
        r = d.get(rid)
        if not r or r["status"] != "scheduled":
            return False
        r["status"] = "sending"
        _save(d)
    try:
        _send(r["to"], r["subject"], r["body"])
        status = "sent"
    except Exception:
        log.exception("Welcome email failed")
        status = "scheduled"                      # try again later
    with _lock:
        d = _load()
        d[rid]["status"] = status
        d[rid]["sent_at"] = datetime.datetime.now(TZ).isoformat(timespec="minutes") if status == "sent" else None
        _save(d)
    if client:
        client.chat_postMessage(channel=r["trainer"], text=(
            f"✅ Welcome email sent to {r['name']} ({r['to']})." if status == "sent"
            else f"⚠️ The welcome email to {r['name']} didn't go out. I'll retry. Tell the bot admin if it keeps failing."))
    log.info("Welcome email to %s: %s", r["to"], status)
    return status == "sent"


def register(app) -> None:
    @app.action("welcome_send")
    def send_now(ack, body, client):
        ack()
        rid = body["actions"][0]["value"]
        if _load().get(rid, {}).get("trainer") != body["user"]["id"]:
            return
        if _deliver(rid, client):
            client.chat_update(channel=body["channel"]["id"], ts=body["message"]["ts"], text="📧 Sent ✅",
                               blocks=[{"type": "section", "text": {"type": "mrkdwn", "text":
                                   body["message"]["blocks"][0]["text"]["text"] + "\n\n*Sent ✅*"}}])

    def loop():
        while True:
            try:
                now = datetime.datetime.now(TZ)
                if now.time() >= SEND_AT:
                    for rid, r in list(_load().items()):
                        if r["status"] == "scheduled" and r["send_on"] <= now.date().isoformat():
                            _deliver(rid, app.client)
            except Exception:
                log.exception("Welcome scheduler failed, retrying in 10 min")
            time.sleep(600)

    threading.Thread(target=loop, name="welcome-emails", daemon=True).start()
