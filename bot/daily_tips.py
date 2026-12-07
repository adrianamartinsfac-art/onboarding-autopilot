"""F7 Daily tips: every training day at 9:00 (Lisbon), post that day's tip in each class channel.

Classes come from data/class_sheets.json (key = channel name, start = class Day 1).
Tips come from the Trainer's Guide (content/trainers-guide/05-daily-tips.csv).
Runs inside the bot (a small background thread): no extra service, no open ports.
Already-posted tips are remembered in data/tips_sent.json, so a restart never posts twice.
"""

import csv
import datetime
import json
import logging
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import google_sheets as gs
from new_hire import get_or_create_channel

HERE = Path(__file__).resolve().parent
TIPS_CSV = HERE.parent / "content" / "trainers-guide" / "05-daily-tips.csv"
SENT = HERE / "data" / "tips_sent.json"
TZ = ZoneInfo("Europe/Lisbon")
POST_AT = datetime.time(9, 0)
log = logging.getLogger("daily_tips")


def tips() -> dict[int, tuple[str, str]]:
    with TIPS_CSV.open(newline="") as f:
        return {int(r["Day"].split()[1]): (r["Topic of the day"], r[list(r)[2]]) for r in csv.DictReader(f)}


def due_today(today: datetime.date) -> list[tuple[str, int]]:
    """[(class channel, training day number)] for classes that train today."""
    out = []
    for key, entry in gs._registry().get("classes", {}).items():
        if not entry.get("start"):
            continue
        days = gs.training_days(datetime.date.fromisoformat(entry["start"]))
        if today in days:
            out.append((key, days.index(today) + 1))
    return out


def message(day: int) -> str:
    topic, tip = tips()[day]
    return f"*Day {day} · {topic}* · tip of the day\n{tip}"


def _sent() -> dict:
    return json.loads(SENT.read_text()) if SENT.exists() else {}


def post_due(client, now: datetime.datetime) -> int:
    sent = _sent()
    today = now.date().isoformat()
    n = 0
    for channel, day in due_today(now.date()):
        if today in sent.get(channel, []):
            continue
        cid, _ = get_or_create_channel(client, channel)
        client.chat_postMessage(channel=cid, text=message(day))
        sent.setdefault(channel, []).append(today)
        SENT.write_text(json.dumps(sent, indent=2))
        n += 1
        log.info("Daily tip Day %s posted in #%s", day, channel)
    return n


def register(app) -> None:
    def loop():
        while True:
            try:
                now = datetime.datetime.now(TZ)
                if now.time() >= POST_AT:
                    post_due(app.client, now)
            except Exception:
                log.exception("Daily tips: failed, will retry in a minute")
            time.sleep(60)

    threading.Thread(target=loop, name="daily-tips", daemon=True).start()
    log.info("Daily tips scheduler on (09:00 Europe/Lisbon, training days only)")
