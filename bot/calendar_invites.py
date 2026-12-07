"""F19 (part 2) Calendar invites, sent by Google itself (the bot never sends email).

Per class (created once, in the trainer's calendar):
  • Training, Days 1–10 (weekdays, 09:00–17:30), with the Zoom training room link
  • Meet the Team, Day 10 12:30–13:00 (training plan), with its Zoom link
Per hire: added as a guest to both; their supervisor + buddy are added to Meet the Team;
and a buddy session on Day 10 14:00–16:30 ("First live calls & cases with your buddy" in the plan).
Permission: calendar.events. The bot only creates/updates the events it made (ids in the registry).
"""

import datetime
import logging

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import google_sheets as gs
import json

log = logging.getLogger("calendar")
TZ = "Europe/Lisbon"


def _cal():
    creds = Credentials.from_authorized_user_info(json.loads(gs.TOKEN.read_text()))
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def _dt(day: datetime.date, hh: int, mm: int) -> dict:
    return {"dateTime": datetime.datetime(day.year, day.month, day.day, hh, mm).isoformat(), "timeZone": TZ}


def _add_guests(cal, event_id: str, emails: list[str]) -> None:
    ev = cal.events().get(calendarId="primary", eventId=event_id).execute()
    have = {a["email"].lower() for a in ev.get("attendees", [])}
    new = [{"email": e} for e in emails if e and e.lower() not in have]
    if new:
        cal.events().patch(calendarId="primary", eventId=event_id, sendUpdates="all",
                           body={"attendees": ev.get("attendees", []) + new}).execute()


def invite_hire(class_key: str, *, name: str, email: str, supervisor_email: str | None,
                buddy_email: str | None) -> list[str]:
    reg = gs._registry()
    entry = reg["classes"][class_key]
    zoom = entry.get("zoom", {})
    days = gs.training_days(datetime.date.fromisoformat(entry["start"]))
    title = class_key.replace("class-", "Class ")
    cal = _cal()
    ids = entry.setdefault("calendar", {})
    made = []

    if "training" not in ids:
        ids["training"] = cal.events().insert(calendarId="primary", sendUpdates="all", body={
            "summary": f"Nimbo onboarding · {title} · Training (Days 1–10)",
            "location": zoom.get("training", ""),
            "description": f"Customer Care onboarding, Days 1–10.\nZoom: {zoom.get('training', '(link in the class sheet)')}",
            "start": _dt(days[0], 9, 0), "end": _dt(days[0], 17, 30),
            "recurrence": ["RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;COUNT=10"]}).execute()["id"]
    if "meet_team" not in ids:
        ids["meet_team"] = cal.events().insert(calendarId="primary", sendUpdates="all", body={
            "summary": f"Nimbo onboarding · {title} · Meet the Team",
            "location": zoom.get("meet_team", ""),
            "description": f"Meet your Customer Care team.\nZoom: {zoom.get('meet_team', '')}",
            "start": _dt(days[9], 12, 30), "end": _dt(days[9], 13, 0)}).execute()["id"]
    gs._save_registry(reg)

    _add_guests(cal, ids["training"], [email])
    made.append("Training, Days 1–10")
    _add_guests(cal, ids["meet_team"], [email, supervisor_email, buddy_email])
    made.append("Meet the Team")
    if buddy_email:
        cal.events().insert(calendarId="primary", sendUpdates="all", body={
            "summary": f"Nimbo onboarding · {name} · First live calls with your buddy",
            "location": zoom.get("training", ""),
            "description": "Day 10: first live calls & cases with your buddy (training plan).",
            "start": _dt(days[9], 14, 0), "end": _dt(days[9], 16, 30),
            "attendees": [{"email": email}, {"email": buddy_email}]}).execute()
        made.append("Buddy session (Day 10)")
    log.info("Calendar invites for %s: %s", name, made)
    return made
