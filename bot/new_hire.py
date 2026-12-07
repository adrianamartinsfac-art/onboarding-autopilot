"""F1 + F20: the /new-hire form.

The trainer types /new-hire in Slack and fills in 1 form per hire. The bot then:
1. checks the form (valid email, start date on a weekday in the future, not already added)
2. creates the class channel #class-[mon]-[year] (or reuses it) and adds the trainer
3. adds the hire to the trainee tracker (data/trainee_tracker.csv, same columns as the
   Trainee tracker tab + the extra fields the next automations need)
4. confirms to the trainer by DM, and warns if access requests are already late
   (the Checklist says: request access 10 business days before the start)
"""

import csv
import datetime
import logging
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRACKER = HERE / "data" / "trainee_tracker.csv"
log = logging.getLogger("nimbo_buddy")

# Same columns as the Trainee tracker tab, then the extras the automations need.
TRACKER_COLUMNS = [
    "Name", "Brand focus", "Language", "Start date", "Supervisor", "Buddy", "Probation ends",
    "Access ready", "Week 1 quiz", "Tools & processes", "Brands", "Average", "Band",
    "First call", "First case", "Attitude", "Retention", "Final feedback",
    # extras
    "Email", "Schedule", "Channels", "Class channel", "Supervisor Slack ID", "Buddy Slack ID",
    "Added by", "Added at",
]

# Only these Slack users can add new hires (Slack user IDs). Add more trainers here.
TRAINERS = {"U0CGYQKQQHF"}   # Slack user IDs allowed to run /new-hire
MAX_NAME = 80

BRANDS = ["Both", "Aglaia", "Kairos"]
SCHEDULES = ["Morning (09:00–18:00)", "Day (10:00–19:00)", "Late (11:00–20:00)"]
LANGUAGES = ["English", "Spanish", "French", "German", "Italian", "Portuguese"]
CHANNELS = ["Phone + chat + email", "Chat + email only"]


def _options(labels):
    return [{"text": {"type": "plain_text", "text": x}, "value": x} for x in labels]


def _input(block_id, label, element, hint=None):
    block = {"type": "input", "block_id": block_id, "label": {"type": "plain_text", "text": label},
             "element": {"action_id": "v", **element}}
    if hint:
        block["hint"] = {"type": "plain_text", "text": hint}
    return block


def _select(placeholder, labels):
    return {"type": "static_select", "placeholder": {"type": "plain_text", "text": placeholder},
            "options": _options(labels)}


FORM = {
    "type": "modal",
    "callback_id": "new_hire_form",
    "title": {"type": "plain_text", "text": "New hire"},
    "submit": {"type": "plain_text", "text": "Add new hire"},
    "close": {"type": "plain_text", "text": "Cancel"},
    "blocks": [
        _input("name", "Full name", {"type": "plain_text_input"}),
        _input("email", "Work email", {"type": "email_text_input"},
               "Their new Nimbo email (from the Google account request)."),
        _input("start", "Start date", {"type": "datepicker"}, "Must be a weekday (Mon–Fri)."),
        _input("brand", "Trained on", _select("Which brand(s)?", BRANDS),
               "One brand = the other brand's day becomes case practice."),
        _input("schedule", "Schedule after go-live", _select("Pick a schedule", SCHEDULES),
               "During training everyone works 09:00–18:00."),
        _input("language", "Language", _select("Pick a language", LANGUAGES)),
        _input("channels", "Channels", _select("Phone or not?", CHANNELS),
               "Phone agents also get a Talkdesk licence."),
        _input("supervisor", "Supervisor", {"type": "users_select"}),
        _input("buddy", "Buddy", {"type": "users_select"}),
    ],
}


def slack_safe(text: str) -> str:
    """Escape &, <, > so a name can't become an @channel ping or a fake link in Slack."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def sheet_safe(value):
    """Stop formula injection: a cell starting with = + - @ would run as a formula in Excel/Sheets."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def business_days_until(day: datetime.date) -> int:
    today, n = datetime.date.today(), 0
    d = today
    while d < day:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def read_tracker() -> list[dict]:
    if not TRACKER.exists():
        return []
    with open(TRACKER, newline="") as f:
        return list(csv.DictReader(f))


def add_to_tracker(row: dict) -> None:
    TRACKER.parent.mkdir(exist_ok=True)
    new = not TRACKER.exists()
    with open(TRACKER, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRACKER_COLUMNS)
        if new:
            w.writeheader()
        w.writerow({k: sheet_safe(v) for k, v in row.items()})
    TRACKER.chmod(0o600)   # personal data (names, emails): only the server owner can read it


def class_channel_name(start: datetime.date) -> str:
    return f"class-{start.day}{start.strftime('%b').lower()}-{start.year}"   # e.g. class-16nov-2026


def get_or_create_channel(client, name: str) -> tuple[str, bool]:
    """Returns (channel id, created?)."""
    for page in client.conversations_list(types="public_channel", exclude_archived=False, limit=200):
        for ch in page["channels"]:
            if ch["name"] == name:
                if ch.get("is_archived"):           # e.g. a cleaned-up test class with the same date
                    try:
                        client.conversations_unarchive(channel=ch["id"])
                    except Exception:
                        log.warning("Can't unarchive #%s, using a new name", name)
                        return get_or_create_channel(client, name + "-b")
                if not ch.get("is_member"):
                    client.conversations_join(channel=ch["id"])
                return ch["id"], False
    ch = client.conversations_create(name=name)["channel"]
    return ch["id"], True


def register(app) -> None:
    @app.command("/new-hire")
    def open_form(ack, body, client):
        if body["user_id"] not in TRAINERS:
            ack("🔒 Only trainers can add new hires. Ask your trainer if you need this.")
            log.warning("Blocked /new-hire from %s", body["user_id"])
            return
        ack()
        client.views_open(trigger_id=body["trigger_id"], view=FORM)

    @app.view("new_hire_form")
    def submit(ack, body, client, view):
        if body["user"]["id"] not in TRAINERS:   # check again: never trust the form alone
            ack(response_action="errors", errors={"name": "Only trainers can add new hires."})
            return
        v = view["state"]["values"]

        def val(block):
            e = v[block]["v"]
            if e["type"] == "static_select":
                return e["selected_option"]["value"]
            if e["type"] == "datepicker":
                return e["selected_date"]
            if e["type"] == "users_select":
                return e["selected_user"]
            return (e.get("value") or "").strip()

        name, email = val("name"), val("email").lower()
        start = datetime.date.fromisoformat(val("start"))

        # 1. check the form: errors show up under the field, the form stays open
        errors = {}
        if not name or len(name) > MAX_NAME:
            errors["name"] = f"Please enter a name (max {MAX_NAME} characters)."
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            errors["email"] = "That doesn't look like an email."
        elif any(r["Email"].lower() == email for r in read_tracker()):
            errors["email"] = "This person is already in the tracker."
        if start <= datetime.date.today():
            errors["start"] = "The start date must be in the future."
        elif start.weekday() >= 5:
            errors["start"] = "Brands are closed at weekends: pick a weekday."
        if val("supervisor") == val("buddy"):
            errors["buddy"] = "The buddy can't be the supervisor."
        if errors:
            ack(response_action="errors", errors=errors)
            return
        ack()
        trainer = body["user"]["id"]
        try:
            _add_new_hire(client, trainer, name, email, start, val)
        except Exception:
            log.exception("New hire failed for %s", name)
            client.chat_postMessage(channel=trainer, text=(
                f"❌ Something went wrong adding *{slack_safe(name)}*. Some steps may be done, "
                "so check the class channel and tracker before you retry. Tell the bot admin."))

    def _add_new_hire(client, trainer, name, email, start, val):

        def real_name(uid):
            u = client.users_info(user=uid)["user"]
            return u.get("real_name") or u["name"]

        # 2. class channel
        channel_name = class_channel_name(start)
        channel_id, created = get_or_create_channel(client, channel_name)
        try:
            client.conversations_invite(channel=channel_id, users=trainer)
        except Exception as e:  # already_in_channel is fine
            if "already_in_channel" not in str(e):
                raise

        # 3. tracker row: local backup file + the class Google Sheet
        row = {
            "Name": name, "Brand focus": val("brand"), "Language": val("language"),
            "Start date": start.isoformat(), "Supervisor": real_name(val("supervisor")),
            "Buddy": real_name(val("buddy")), "Access ready": False, "First call": False,
            "First case": False, "Email": email, "Schedule": val("schedule"),
            "Channels": val("channels"), "Class channel": f"#{channel_name}",
            "Supervisor Slack ID": val("supervisor"), "Buddy Slack ID": val("buddy"),
            "Added by": real_name(trainer),
            "Added at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        add_to_tracker(row)
        sheet_line, sheet_created, sheet_link = "", False, ""
        try:
            import google_sheets
            title = f"Nimbo onboarding · {start.day} {start.strftime('%b %Y')}"
            sheet_id, sheet_created = google_sheets.get_or_create_class_sheet(channel_name, title)
            slot = google_sheets.add_hire(channel_name, {
                "name": name, "language": val("language"), "brand": val("brand"),
                "channels": val("channels"), "schedule": val("schedule"), "email": email,
                "supervisor": row["Supervisor"], "buddy": row["Buddy"], "start": start})
            sheet_link = google_sheets.url(sheet_id)
            sheet_line = (f"• 📊 *New class sheet created:* <{sheet_link}|{title}>" if sheet_created
                          else f"• Added to the class sheet: <{sheet_link}|{title}>")
        except Exception as e:
            log.exception("Google Sheets failed")
            hint = "the Google login expired" if "invalid_grant" in str(e) else "Google didn't answer"
            sheet_line = (f"• ⚠️ NOT added to the class Google Sheet ({hint}). It's saved in the backup "
                          "tracker on the server. Tell the bot admin.")
        log.info("New hire added: %s, starts %s, %s", name, start, channel_name)

        # 4. confirm to the trainer
        days = business_days_until(start)
        warning = ""
        if days < 10:
            warning = (f"\n\n⚠️ *Heads up:* only {days} business days until the start. Access requests "
                       "need 10, so some logins may not be ready on Day 1. Request everything today.")
        client.chat_postMessage(channel=trainer, text=(
            f"✅ *{slack_safe(name)}* is in!\n"
            f"• Starts *{start.strftime('%a %d %b %Y')}* · trained on *{val('brand')}* · {val('language')}\n"
            f"• {val('channels')} · after go-live: {val('schedule')}\n"
            f"• Supervisor <@{val('supervisor')}> · buddy <@{val('buddy')}>\n"
            f"• Class channel <#{channel_id}> ({'just created' if created else 'already there'}, you're in it)\n"
            + sheet_line
            + warning
        ))
        client.chat_postMessage(channel=channel_id, text=(
            f"👋 New joiner on the way: *{slack_safe(name)}* ({val('brand')}), starting "
            f"{start.strftime('%a %d %b')}."
        ))
        zoom_line = ""
        try:   # F19: Zoom training room + Meet the Team, once per class, into Tab 1
            import zoom_links
            z = zoom_links.ensure_class_links(channel_name)
            zoom_line = f"🎥 Zoom: <{z['training']}|training room> · <{z['meet_team']}|Meet the Team> (also in Tab 1)"
        except Exception:
            log.exception("Zoom links failed")
        if zoom_line and sheet_created:
            client.chat_postMessage(channel=channel_id, text=zoom_line)
        try:   # F19: calendar invites (Google emails them): training, Meet the Team, buddy session
            import calendar_invites

            def email_of(uid):
                try:
                    return client.users_info(user=uid)["user"].get("profile", {}).get("email")
                except Exception:
                    return None
            made = calendar_invites.invite_hire(channel_name, name=name, email=email,
                                                supervisor_email=email_of(val("supervisor")),
                                                buddy_email=email_of(val("buddy")))
            client.chat_postMessage(channel=trainer, text=(
                f"📅 Calendar invites sent for {slack_safe(name)}: " + " · ".join(made)))
        except Exception as e:
            log.exception("Calendar invites failed")
            client.chat_postMessage(channel=trainer, text=(
                f"⚠️ Couldn't send the calendar invites for {slack_safe(name)}"
                + (" (the Google login needs Calendar)" if "insufficient" in str(e).lower() else "") + ". Tell the bot admin."))
        try:   # F2 + F17: one Jira ticket per IT tool, linked + ticked in the class sheet
            import jira_access
            tickets = jira_access.open_tickets({
                "name": name, "email": email, "start": start, "supervisor": row["Supervisor"],
                "brand": val("brand"), "language": val("language")}, channel_name)
            if sheet_link:
                google_sheets.mark_requested(channel_name, slot, tickets)
            client.chat_postMessage(channel=trainer, text=(
                f"🎫 *{len(tickets)} access requests opened in Jira* for {slack_safe(name)} "
                "(IT + Brand Contact), all ticked as Requested in the class sheet:\n"
                + "\n".join(f"• <{u}|{k}> {t}" for t, k, u in tickets)))
        except Exception:
            log.exception("Jira access requests failed")
            client.chat_postMessage(channel=trainer, text=(
                f"⚠️ Couldn't open the Jira access requests for {slack_safe(name)}. Request them by hand "
                "(Trainer's Guide › New hire setup) and tell the bot admin."))
        try:   # F4: welcome email (Trainer's Guide template), send now or on the Friday before
            import welcome_email
            z = google_sheets._registry()["classes"].get(channel_name, {}).get("zoom", {})
            welcome_email.prepare(client, trainer=trainer, hire={
                "name": name, "email": email, "start": start, "trainer": real_name(trainer),
                "supervisor": row["Supervisor"], "buddy": row["Buddy"], "schedule": val("schedule"),
                "zoom": z.get("training", "")})
        except Exception:
            log.exception("Welcome email prep failed")
        try:   # F18: the supervisor confirms supervisor + buddy with a button
            import confirm
            confirm.ask(client, name=name, class_key=channel_name, start=start,
                        supervisor=val("supervisor"), buddy=val("buddy"), trainer=trainer)
        except Exception:
            log.exception("Could not ask the supervisor to confirm")
        if sheet_created:
            client.chat_postMessage(channel=channel_id, text=(
                f"📊 This class's onboarding sheet: <{sheet_link}|{title}>. Tracker now, personal plans soon. "
                "(Private until the trainer shares it.)"))
