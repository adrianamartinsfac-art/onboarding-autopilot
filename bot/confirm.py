"""F18 Supervisor + buddy confirmation.

After /new-hire, the supervisor gets a DM with 2 buttons: ✅ Confirm / ⚠️ Something's wrong.
✅ → the trainer is told and the class sheet notes it. ⚠️ → the trainer is told to check.
No answer in 2 business days → reminder to the Customer Care manager (MANAGER; until set: the trainer).
Only the supervisor who was asked can press the buttons. State: data/confirmations.json.
"""

import datetime
import json
import logging
import secrets
import threading
import time
from pathlib import Path

import google_sheets as gs

HERE = Path(__file__).resolve().parent
STATE = HERE / "data" / "confirmations.json"
MANAGER = None            # Customer Care manager's Slack ID; None = remind the trainer instead
REMIND_AFTER = 2          # business days
log = logging.getLogger("confirm")
_lock = threading.Lock()


def _load() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def _save(d: dict) -> None:
    STATE.write_text(json.dumps(d, indent=2))
    STATE.chmod(0o600)


def business_days_between(a: datetime.date, b: datetime.date) -> int:
    n, d = 0, a
    while d < b:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def ask(client, *, name, class_key, start, supervisor, buddy, trainer) -> None:
    rid = secrets.token_hex(4)
    text = (f"👋 Hi! You're down as the *supervisor* of *{name}* (starts {start.strftime('%a %d %b')}), "
            f"with <@{buddy}> as their *buddy*. Is that right?")
    client.chat_postMessage(channel=supervisor, text=text, blocks=[
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {"type": "actions", "elements": [
            {"type": "button", "style": "primary", "action_id": "sup_confirm", "value": rid,
             "text": {"type": "plain_text", "text": "✅ Confirm"}},
            {"type": "button", "action_id": "sup_wrong", "value": rid,
             "text": {"type": "plain_text", "text": "⚠️ Something's wrong"}}]}])
    with _lock:
        d = _load()
        d[rid] = {"name": name, "class": class_key, "supervisor": supervisor, "buddy": buddy,
                  "trainer": trainer, "asked": datetime.date.today().isoformat(),
                  "status": "waiting", "reminded": False}
        _save(d)
    log.info("Asked %s to confirm supervisor/buddy for %s", supervisor, name)


def register(app) -> None:
    def handle(body, client, ok: bool):
        rid, user = body["actions"][0]["value"], body["user"]["id"]
        with _lock:
            d = _load()
            r = d.get(rid)
            if not r or user != r["supervisor"] or r["status"] != "waiting":
                return
            r["status"] = "confirmed" if ok else "wrong"
            r["answered"] = datetime.date.today().isoformat()
            _save(d)
        done = "✅ Thanks, confirmed!" if ok else "⚠️ Thanks, the trainer will check it with you."
        client.chat_update(channel=body["channel"]["id"], ts=body["message"]["ts"],
                           text=done, blocks=[{"type": "section", "text": {"type": "mrkdwn", "text":
                               body["message"]["blocks"][0]["text"]["text"] + f"\n\n*{done}*"}}])
        if ok:
            client.chat_postMessage(channel=r["trainer"], text=(
                f"✅ <@{user}> confirmed: supervisor of *{r['name']}*, with <@{r['buddy']}> as buddy."))
            try:
                gs.note_hire(r["class"], r["name"],
                             f"✅ Supervisor + buddy confirmed by the supervisor ({datetime.date.today():%d %b}).")
            except Exception:
                log.exception("Could not note the confirmation in the class sheet")
        else:
            client.chat_postMessage(channel=r["trainer"], text=(
                f"⚠️ <@{user}> says the supervisor/buddy setup for *{r['name']}* is wrong. "
                "Check with them and fix it in the class sheet."))
        log.info("Supervisor %s answered %s for %s", user, r["status"], r["name"])

    @app.action("sup_confirm")
    def confirm(ack, body, client):
        ack()
        handle(body, client, True)

    @app.action("sup_wrong")
    def wrong(ack, body, client):
        ack()
        handle(body, client, False)

    def reminders():
        while True:
            try:
                today = datetime.date.today()
                with _lock:
                    d = _load()
                    due = [(k, r) for k, r in d.items() if r["status"] == "waiting" and not r["reminded"]
                           and business_days_between(datetime.date.fromisoformat(r["asked"]), today) >= REMIND_AFTER]
                    for k, r in due:
                        to = MANAGER or r["trainer"]
                        app.client.chat_postMessage(channel=to, text=(
                            f"⏰ <@{r['supervisor']}> hasn't confirmed the supervisor/buddy for *{r['name']}* "
                            f"after {REMIND_AFTER} business days."
                            + ("" if MANAGER else " Tag the Customer Care manager (Trainer's Guide checklist).")))
                        r["reminded"] = True
                        log.info("Reminder sent for %s", r["name"])
                    if due:
                        _save(d)
            except Exception:
                log.exception("Confirmation reminders failed, retrying in 10 min")
            time.sleep(600)

    threading.Thread(target=reminders, name="confirm-reminders", daemon=True).start()
