"""F19 (part 1) Zoom links for each class: a reusable training room + the Meet the Team meeting.

Created once per class (idempotent), written into the class sheet (Tab 1, TRAINING LINKS).
Free Zoom account (40-min meetings: fine for the demo). Server-to-Server OAuth app, keys in
SECRETS.env (ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID, ZOOM_CLIENT_SECRET). Scope: create meetings only.
"""

import datetime
import logging
from pathlib import Path

import requests

import google_sheets as gs

HERE = Path(__file__).resolve().parent
log = logging.getLogger("zoom")
MEET_THE_TEAM = (10, datetime.time(12, 30), 30)      # training day, time, minutes (from the plan)


def _secrets() -> dict:
    return dict(l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)


def _token() -> str:
    s = _secrets()
    r = requests.post("https://zoom.us/oauth/token", timeout=30,
                      params={"grant_type": "account_credentials", "account_id": s["ZOOM_ACCOUNT_ID"].strip()},
                      auth=(s["ZOOM_CLIENT_ID"].strip(), s["ZOOM_CLIENT_SECRET"].strip()))
    r.raise_for_status()
    return r.json()["access_token"]


def _meeting(token: str, body: dict) -> str:
    r = requests.post("https://api.zoom.us/v2/users/me/meetings", timeout=30,
                      headers={"Authorization": f"Bearer {token}"}, json=body)
    r.raise_for_status()
    return r.json()["join_url"]


def ensure_class_links(class_key: str) -> dict:
    """Returns {'training': url, 'meet_team': url}; creates them the first time only."""
    reg = gs._registry()
    entry = reg["classes"][class_key]
    if entry.get("zoom"):
        return entry["zoom"]
    if not entry.get("start"):
        raise ValueError("class has no start date yet")
    days = gs.training_days(datetime.date.fromisoformat(entry["start"]))
    day, at, minutes = MEET_THE_TEAM
    tok = _token()
    title = class_key.replace("class-", "Class ")
    links = {
        "training": _meeting(tok, {"topic": f"Nimbo onboarding · {title} · training room", "type": 3,
                                   "settings": {"join_before_host": False, "waiting_room": True}}),
        "meet_team": _meeting(tok, {"topic": f"Nimbo onboarding · {title} · Meet the Team", "type": 2,
                                    "start_time": datetime.datetime.combine(days[day - 1], at).isoformat(),
                                    "timezone": "Europe/Lisbon", "duration": minutes,
                                    "settings": {"waiting_room": True}}),
    }
    entry["zoom"] = links
    gs._save_registry(reg)
    sheets, _ = gs._services()
    sheets.spreadsheets().values().update(
        spreadsheetId=entry["id"], range=f"'{gs.INFO}'!B{gs.LINKS_TITLE + 2}", valueInputOption="RAW",
        body={"values": [[links["training"]], [links["meet_team"]]]}).execute()
    log.info("Zoom links created for %s", class_key)
    return links
