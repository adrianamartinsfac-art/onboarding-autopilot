"""Google Sheets for the onboardings: 1 class = 1 sheet ("Nimbo onboarding · Dec 2026").

Same structure as a classic CS onboarding file, Nimbo-ified:
  Tab 1 "Class info"     new joiners · training links · access checklist · attendance
  Tab 2 "Training plan"  the standard 10-day plan with real dates, adapted to the class's brands,
                         plus an "Extra days" table for hires who need more time
  Tab 3 "Results"        scores + status, weekly tracking (calls/cases per day, ratings, comments,
                         supervisor read), scoring + feedback guide
Each tab has fixed slots for up to CAPACITY hires; every /new-hire fills the next free slot.

Permission: drive.file = the bot only sees files it created. Sheets stay private to the owner
(the trainer) until they share them. Which sheet belongs to which class: data/class_sheets.json.
"""

import csv
import re
import datetime
import json
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

HERE = Path(__file__).resolve().parent
TOKEN = HERE / "google_token.json"
REGISTRY = HERE / "data" / "class_sheets.json"
FOLDER_NAME = "Nimbo onboardings"
CAPACITY = 12                      # hires per class sheet
INFO = "Class info"

# ---- Tab 1 layout (row numbers are 1-based, as in the sheet) ----
NJ_TITLE, NJ_HEAD = 3, 4
NJ_FIRST = 5                                   # new joiners: rows 5..16
NJ_COLS = ["Name", "Language", "Brand", "Channels", "Schedule", "Email", "Supervisor",
           "Buddy", "Start date", "Probation ends", "Comments"]
LINKS_TITLE = NJ_FIRST + CAPACITY + 1          # 18
LINKS = ["Zoom: training room (Days 1–10, same link every day)", "Zoom: Meet the Team (Day 10, 12:30)"]
AC_TITLE = LINKS_TITLE + len(LINKS) + 3        # 23
AC_GROUP, AC_HEAD, AC_FIRST = AC_TITLE + 1, AC_TITLE + 2, AC_TITLE + 3   # 24, 25, 26..37
AT_TITLE = AC_FIRST + CAPACITY + 1             # 39
AT_HEAD, AT_FIRST = AT_TITLE + 1, AT_TITLE + 2  # 40, 41..52
DAYS = 10
PLAN = "Training plan"
PLAN_CSV = HERE.parent / "content" / "trainers-guide" / "04-training-plan.csv"

# Access checklist: (tool, who needs it, requested via Jira?)
EVERYONE, PHONE, AGLAIA, KAIROS = "everyone", "phone", "aglaia", "kairos"
TOOLS = [
    ("Google account", EVERYONE, True), ("Laptop + headset", EVERYONE, True),
    ("Slack", EVERYONE, True), ("Salesforce", EVERYONE, True), ("Talkdesk", EVERYONE, True),
    ("Notion", EVERYONE, True),
    ("Shopify: Aglaia", AGLAIA, False), ("Global-e", AGLAIA, False),
    ("Aglaia returns portal", AGLAIA, False), ("Aglaia Academy", AGLAIA, False),
    ("Shopify: Kairos", KAIROS, False), ("Loop", KAIROS, False), ("Kairos Academy", KAIROS, False),
]

# colours
BLACK = {"red": 0.13, "green": 0.13, "blue": 0.13}
WHITE = {"red": 1, "green": 1, "blue": 1}
GREY = {"red": 0.9, "green": 0.9, "blue": 0.9}
NA_GREY = {"red": 0.8, "green": 0.8, "blue": 0.8}
IT_BLUE = {"red": 0.74, "green": 0.84, "blue": 0.96}
AGLAIA_PINK = {"red": 0.96, "green": 0.8, "blue": 0.86}
KAIROS_ORANGE = {"red": 0.99, "green": 0.85, "blue": 0.66}


def col(i: int) -> str:
    """0 -> A, 26 -> AA"""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _tool_columns():
    """[(tool, needs, jira?, first column index)], starting at column B (index 1)."""
    out, c = [], 1
    for tool, needs, jira in TOOLS:
        out.append((tool, needs, jira, c))
        c += 3 if jira else 2
    return out, c


def _services():
    creds = Credentials.from_authorized_user_info(json.loads(TOKEN.read_text()))
    return (build("sheets", "v4", credentials=creds, cache_discovery=False),
            build("drive", "v3", credentials=creds, cache_discovery=False))


def _registry() -> dict:
    return json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}


def _save_registry(reg: dict) -> None:
    REGISTRY.parent.mkdir(exist_ok=True)
    REGISTRY.write_text(json.dumps(reg, indent=2))
    REGISTRY.chmod(0o600)


def url(sheet_id: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"


def training_days(start: datetime.date) -> list[datetime.date]:
    days, d = [], start
    while len(days) < DAYS:
        if d.weekday() < 5:
            days.append(d)
        d += datetime.timedelta(days=1)
    return days


# ---------- formatting helpers (Sheets API requests) ----------
def _rng(tab, r1, c1, r2, c2):
    """1-based rows, 0-based columns, inclusive -> GridRange"""
    return {"sheetId": tab, "startRowIndex": r1 - 1, "endRowIndex": r2,
            "startColumnIndex": c1, "endColumnIndex": c2 + 1}


def _fmt(tab, r1, c1, r2, c2, bg=None, bold=False, fg=None, size=None, wrap=False, center=False):
    f = {"textFormat": {"bold": bold}}
    if fg:
        f["textFormat"]["foregroundColor"] = fg
    if size:
        f["textFormat"]["fontSize"] = size
    if bg:
        f["backgroundColor"] = bg
    if wrap:
        f["wrapStrategy"] = "WRAP"
    if center:
        f["horizontalAlignment"] = "CENTER"
    return {"repeatCell": {"range": _rng(tab, r1, c1, r2, c2), "cell": {"userEnteredFormat": f},
                           "fields": "userEnteredFormat(" + ",".join(
                               k for k in ("textFormat", "backgroundColor", "wrapStrategy",
                                           "horizontalAlignment") if k in f) + ")"}}


def _merge(tab, r1, c1, r2, c2):
    return {"mergeCells": {"range": _rng(tab, r1, c1, r2, c2), "mergeType": "MERGE_ALL"}}


def _checkbox(tab, r1, c1, r2, c2):
    return {"setDataValidation": {"range": _rng(tab, r1, c1, r2, c2),
                                  "rule": {"condition": {"type": "BOOLEAN"}}}}


def _section(tab, row, last_col, title):
    return [_merge(tab, row, 0, row, last_col),
            _fmt(tab, row, 0, row, last_col, bg=BLACK, bold=True, fg=WHITE, size=12)]


# ---------- Tab 1: build the empty template ----------
def _build_class_info(sheets, sheet_id, tab, title):
    tools, ac_end = _tool_columns()
    last = max(len(NJ_COLS) - 1, ac_end - 1)
    v = {}   # (row, col) -> value

    def put(r, c, val):
        v[(r, c)] = val

    put(1, 0, f"{title} · Class info")
    # new joiners
    put(NJ_TITLE, 0, "NEW JOINERS · supervisor / buddy not confirmed in 2 business days → tag the Customer Care manager")
    for i, h in enumerate(NJ_COLS):
        put(NJ_HEAD, i, h)
    for r in range(NJ_FIRST, NJ_FIRST + CAPACITY):
        put(r, 9, f'=IF(I{r}="","",I{r}+30)')          # probation ends = start + 30 days
    # links
    put(LINKS_TITLE, 0, "TRAINING LINKS")
    put(LINKS_TITLE + 1, 0, "Description")
    put(LINKS_TITLE + 1, 1, "Link")
    for i, name in enumerate(LINKS):
        put(LINKS_TITLE + 2 + i, 0, name)
    # access checklist
    put(AC_TITLE, 0, "ACCESS CHECKLIST · tick when the request is sent / confirmed · grey = not needed")
    put(AC_HEAD, 0, "Name")
    for tool, needs, jira, c in tools:
        put(AC_GROUP, c, tool)
        subs = ["Jira #", "Requested", "Confirmed"] if jira else ["Requested", "Confirmed"]
        for j, s in enumerate(subs):
            put(AC_HEAD, c + j, s)
    for k in range(CAPACITY):
        put(AC_FIRST + k, 0, f"=IF(A{NJ_FIRST + k}=\"\",\"\",A{NJ_FIRST + k})")
    # attendance
    put(AT_TITLE, 0, "ATTENDANCE · P = present · L = late · A = absent (justified absences: note it in Comments)")
    put(AT_HEAD, 0, "Name")
    for d in range(DAYS):
        put(AT_HEAD, 1 + d, f"Day {d + 1}")
    put(AT_HEAD, DAYS + 1, "Absences")
    put(AT_HEAD, DAYS + 2, "Late")
    for k in range(CAPACITY):
        r = AT_FIRST + k
        put(r, 0, f"=IF(A{NJ_FIRST + k}=\"\",\"\",A{NJ_FIRST + k})")
        put(r, DAYS + 1, f'=IF(A{r}="","",COUNTIF(B{r}:{col(DAYS)}{r},"A"))')
        put(r, DAYS + 2, f'=IF(A{r}="","",COUNTIF(B{r}:{col(DAYS)}{r},"L"))')

    # write all values as a grid (USER_ENTERED so formulas work; this is our own template text)
    max_r = max(r for r, _ in v)
    grid = [[v.get((r, c), "") for c in range(last + 1)] for r in range(1, max_r + 1)]
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet_id, range=f"'{INFO}'!A1", valueInputOption="USER_ENTERED",
        body={"values": grid}).execute()

    req = [_fmt(tab, 1, 0, 1, last, bold=True, size=16)]
    for row in (NJ_TITLE, LINKS_TITLE, AC_TITLE, AT_TITLE):
        req += _section(tab, row, last, "")
    req += [
        _fmt(tab, NJ_HEAD, 0, NJ_HEAD, len(NJ_COLS) - 1, bg=GREY, bold=True),
        _fmt(tab, NJ_FIRST, 0, NJ_FIRST + CAPACITY - 1, 0, bg=GREY),
        {"repeatCell": {"range": _rng(tab, NJ_FIRST, 8, NJ_FIRST + CAPACITY - 1, 9),
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "ddd dd mmm yyyy"}}},
                        "fields": "userEnteredFormat.numberFormat"}},
        _fmt(tab, LINKS_TITLE + 1, 0, LINKS_TITLE + 1, 1, bg=GREY, bold=True),
        _fmt(tab, AC_HEAD, 0, AC_HEAD, ac_end - 1, bg=GREY, bold=True, center=True),
        _fmt(tab, AC_FIRST, 0, AC_FIRST + CAPACITY - 1, 0, bg=GREY),
        _fmt(tab, AT_HEAD, 0, AT_HEAD, DAYS + 2, bg=GREY, bold=True, center=True, wrap=True),
        _fmt(tab, AT_FIRST, 0, AT_FIRST + CAPACITY - 1, 0, bg=GREY),
        _fmt(tab, AT_FIRST, 1, AT_FIRST + CAPACITY - 1, DAYS + 2, center=True),
        {"updateDimensionProperties": {"range": {"sheetId": tab, "dimension": "COLUMNS",
                                                 "startIndex": 0, "endIndex": 1},
                                       "properties": {"pixelSize": 230}, "fields": "pixelSize"}},
        {"updateDimensionProperties": {"range": {"sheetId": tab, "dimension": "COLUMNS",
                                                 "startIndex": 1, "endIndex": last + 1},
                                       "properties": {"pixelSize": 110}, "fields": "pixelSize"}},
    ]
    for tool, needs, jira, c in tools:
        w = 3 if jira else 2
        colour = IT_BLUE if jira else (AGLAIA_PINK if needs == AGLAIA else KAIROS_ORANGE)
        req += [_merge(tab, AC_GROUP, c, AC_GROUP, c + w - 1),
                _fmt(tab, AC_GROUP, c, AC_GROUP, c + w - 1, bg=colour, bold=True, center=True),
                _checkbox(tab, AC_FIRST, c + w - 2, AC_FIRST + CAPACITY - 1, c + w - 1)]
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()


def get_or_create_class_sheet(class_key: str, title: str) -> tuple[str, bool]:
    """class_key e.g. 'class-dec-2026'. Returns (sheet id, created now?)."""
    reg = _registry()
    if class_key in reg.get("classes", {}):
        return reg["classes"][class_key]["id"], False

    sheets, drive = _services()
    if "folder_id" not in reg:
        folder = drive.files().create(fields="id", body={
            "name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"}).execute()
        reg["folder_id"] = folder["id"]

    sheet = sheets.spreadsheets().create(fields="spreadsheetId,sheets.properties", body={
        "properties": {"title": title, "locale": "en_GB", "timeZone": "Europe/Lisbon"},
        "sheets": [{"properties": {"title": INFO, "gridProperties": {
            "rowCount": AT_FIRST + CAPACITY + 5, "columnCount": 40}}}],
    }).execute()
    sheet_id = sheet["spreadsheetId"]
    tab = sheet["sheets"][0]["properties"]["sheetId"]
    drive.files().update(fileId=sheet_id, addParents=reg["folder_id"], removeParents="root",
                         fields="id").execute()
    _build_class_info(sheets, sheet_id, tab, title)

    reg.setdefault("classes", {})[class_key] = {"id": sheet_id, "info_tab": tab, "start": None}
    _save_registry(reg)
    return sheet_id, True


def add_hire(class_key: str, hire: dict) -> int:
    """Fills the next free slot in every section. hire keys: name, language, brand, channels,
    schedule, email, supervisor, buddy, start (date), comments. Returns the slot number (1-based)."""
    reg = _registry()
    entry = reg["classes"][class_key]
    sheet_id, tab = entry["id"], entry["info_tab"]
    sheets, _ = _services()

    names = sheets.spreadsheets().values().get(
        spreadsheetId=sheet_id, range=f"'{INFO}'!A{NJ_FIRST}:A{NJ_FIRST + CAPACITY - 1}").execute().get("values", [])
    filled = [r for r in names if r and r[0].strip()]
    k = len(filled)
    if k >= CAPACITY:
        raise RuntimeError(f"This class sheet is full ({CAPACITY} hires).")
    row = NJ_FIRST + k

    # class Day 1 = the first hire's start date; attendance headers get the real dates
    start = hire["start"]
    comments = hire.get("comments", "")
    if entry["start"] is None:
        entry["start"] = start.isoformat()
        _save_registry(reg)
        days = training_days(start)
        sheets.spreadsheets().values().update(
            spreadsheetId=sheet_id, range=f"'{INFO}'!B{AT_HEAD}", valueInputOption="RAW",
            body={"values": [[f"Day {i + 1}\n{d.strftime('%a %d %b')}" for i, d in enumerate(days)]]}).execute()
    elif entry["start"] != start.isoformat():
        comments = (f"Starts {start.strftime('%a %d %b')} (class Day 1 = "
                    f"{datetime.date.fromisoformat(entry['start']).strftime('%a %d %b')}). " + comments).strip()

    # text cells: RAW, so nothing typed in the form can run as a formula
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet_id, range=f"'{INFO}'!A{row}:H{row}", valueInputOption="RAW",
        body={"values": [[hire["name"], hire["language"], hire["brand"], hire["channels"],
                          hire["schedule"], hire["email"], hire["supervisor"], hire["buddy"]]]}).execute()
    sheets.spreadsheets().values().update(       # the date is our own value, not user text
        spreadsheetId=sheet_id, range=f"'{INFO}'!I{row}", valueInputOption="USER_ENTERED",
        body={"values": [[start.isoformat()]]}).execute()
    if comments:
        sheets.spreadsheets().values().update(
            spreadsheetId=sheet_id, range=f"'{INFO}'!K{row}", valueInputOption="RAW",
            body={"values": [[comments]]}).execute()

    # access checklist: tools this hire doesn't need -> "N/A", grey, no checkbox
    ac_row = AC_FIRST + k
    tools, _ = _tool_columns()
    req, na_values = [], []
    for tool, needs, jira, c in tools:
        needed = (needs == EVERYONE or
                  (needs == PHONE and hire["channels"].startswith("Phone")) or
                  (needs == AGLAIA and hire["brand"] in ("Aglaia", "Both")) or
                  (needs == KAIROS and hire["brand"] in ("Kairos", "Both")))
        w = 3 if jira else 2
        if not needed:
            req += [{"setDataValidation": {"range": _rng(tab, ac_row, c, ac_row, c + w - 1)}},
                    _fmt(tab, ac_row, c, ac_row, c + w - 1, bg=NA_GREY, center=True)]
            na_values.append((c, w))
    if req:
        sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()
        data = [{"range": f"'{INFO}'!{col(c)}{ac_row}:{col(c + w - 1)}{ac_row}", "values": [["N/A"] * w]}
                for c, w in na_values]
        sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
            "valueInputOption": "RAW", "data": data}).execute()
    refresh_training_plan(class_key)
    ensure_results(class_key)
    return k + 1


# ================= Tab 2: Training plan =================
# Week blocks: 5 days side by side, 3 columns per day (Time | Session | Guidelines).
# Rows are rebuilt every time a hire is added, so the plan follows the class's brand mix.
# The "Extra days" table below is filled by the trainer and never overwritten.
PL_LEGEND = 3
PL_WEEK1 = 5                       # per week: day bar, date row +1, column headers +2, sessions +3
PL_ROWS = 12                       # session rows reserved per day
PL_WEEK_SPAN = 3 + PL_ROWS + 1     # 16
PL_EXTRA = PL_WEEK1 + 2 * PL_WEEK_SPAN + 1   # 38
PL_EXTRA_NOTE, PL_EXTRA_HEAD, PL_EXTRA_FIRST = PL_EXTRA + 1, PL_EXTRA + 2, PL_EXTRA + 3
# Extra days table: (header, first col, last col) — spans line up with the plan's column widths
PL_EXTRA_COLS = [("Name", 0, 1), ("Extra days", 2, 2), ("Dates", 3, 5),
                 ("Focus: what to practise", 6, 6), ("Agreed with (supervisor)", 7, 9), ("Comments", 10, 11)]
PL_EXTRA_LAST = 11
PL_DAY_W = 4                       # Time | Session | Guidelines | Done
PL_DAY_STEP = PL_DAY_W + 1         # + a thin spacer column between days
PL_LAST_COL = 4 * PL_DAY_STEP + PL_DAY_W - 1   # X
PL_HELPER = 25                     # hidden column Z: Z1 = class Day 10 (for the Extra days dates)
PL_COLS = PL_HELPER + 1
PL_LAYOUT = 3

# legend: (label, colour, which session types)
PLAN_COLOURS = [
    ("Theory", {"red": 0.79, "green": 0.87, "blue": 0.97}),
    ("Tools", {"red": 0.86, "green": 0.81, "blue": 0.96}),
    ("Hands-on", {"red": 0.99, "green": 0.88, "blue": 0.75}),
    ("Shadowing", {"red": 0.80, "green": 0.93, "blue": 0.80}),
    ("Assessment", {"red": 0.98, "green": 0.76, "blue": 0.76}),
    ("People time", {"red": 1.0, "green": 0.95, "blue": 0.70}),
    ("Break", {"red": 0.93, "green": 0.93, "blue": 0.93}),
]


def _kind(session_type: str) -> str:
    t = session_type.lower()
    if t == "break":
        return "Break"
    if "assessment" in t:
        return "Assessment"
    if "shadowing" in t:
        return "Shadowing"
    if t in ("team building", "trainer moment"):
        return "People time"
    if t == "live tool":
        return "Tools"
    if "deck" in t or "e-learning" in t:
        return "Theory"
    return "Hands-on"     # practice, activity, role play


def _plan_rows():
    with PLAN_CSV.open(newline="") as f:
        return list(csv.DictReader(f))


def _end(start: str, dur: str) -> str:
    h, m = map(int, start.split(":"))
    dh, dm = map(int, dur.split(":"))
    t = h * 60 + m + dh * 60 + dm
    return f"{t // 60:02d}:{t % 60:02d}"


def _audiences(brands: list[str]) -> set[str]:
    """Which 'For' values of the plan apply to this class."""
    out = {"All"}
    if any(b in ("Aglaia", "Both") for b in brands):
        out.add("Aglaia")
    if any(b in ("Kairos", "Both") for b in brands):
        out.add("Kairos")
    if "Kairos" in brands:
        out.add("Kairos-only hires")
    if "Aglaia" in brands:
        out.add("Aglaia-only hires")
    return out


def plan_for_class(brands: list[str]) -> dict[int, list[dict]]:
    """Day number -> sessions [{time, text, ref, kind}]. Parallel brand tracks at the same
    time share one cell ("Aglaia + Both: ... / Kairos only: ...")."""
    want = _audiences(brands)
    days: dict[int, dict[str, list]] = {}
    for r in _plan_rows():
        if r["For"] not in want:
            continue
        d = int(r["Day"].split()[1])
        days.setdefault(d, {}).setdefault(r["Start"], []).append(r)
    labels = {"Aglaia": "Aglaia + Both", "Kairos": "Kairos + Both",
              "Kairos-only hires": "Kairos only", "Aglaia-only hires": "Aglaia only"}
    out = {}
    for d, slots in days.items():
        out[d] = []
        for start in sorted(slots):
            rs = slots[start]
            for x in rs:   # the track label already says who it's for
                x["Session"] = re.sub(r",? instead of \w+ training", "", x["Session"])
            if len(rs) == 1:
                text = rs[0]["Session"]
            else:
                text = "\n".join(f"{labels.get(x['For'], x['For'])}: {x['Session']}" for x in rs)
            refs = sorted({x["Guidelines link"] for x in rs if x["Guidelines link"] != "—"})
            out[d].append({"time": f"{start}–{_end(start, rs[0]['Duration'])}", "text": text,
                           "ref": ", ".join(refs), "kind": _kind(rs[0]["Type"])})
    return out


def _extra_rows_old(sheets, sheet_id) -> list[list]:
    """Trainer entries from layouts 1-2 (A name, B days, E focus, F agreed, G comments)."""
    rows = sheets.spreadsheets().values().get(
        spreadsheetId=sheet_id, range=f"'{PLAN}'!A{PL_EXTRA + 2}:G{PL_EXTRA + 1 + CAPACITY}",
        valueRenderOption="UNFORMATTED_VALUE").execute().get("values", [])
    out = []
    for r in rows:
        r = r + [""] * (7 - len(r))
        if any(str(x).strip() for x in (r[0], r[1], r[4], r[5], r[6])):
            out.append([r[0], r[1], r[4], r[5], r[6]])
    return out


def _cols(tab, start, end, **props):
    fields = ",".join(props)
    return {"updateDimensionProperties": {"range": {"sheetId": tab, "dimension": "COLUMNS",
                                                    "startIndex": start, "endIndex": end},
                                          "properties": props, "fields": fields}}


def _build_extra(sheets, sheet_id, tab, keep: list[list]) -> None:
    """(Re)builds the Extra days table. keep = [[name, days, focus, agreed, comments], ...]"""
    top, last = PL_EXTRA, PL_EXTRA_FIRST + CAPACITY - 1
    whole = _rng(tab, top, 0, last + 2, PL_HELPER - 1)
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
        {"unmergeCells": {"range": whole}}, {"setDataValidation": {"range": whole}},
        {"repeatCell": {"range": whole, "cell": {"userEnteredFormat": {}}, "fields": "userEnteredFormat"}},
        {"updateBorders": {"range": whole, **{k: {"style": "NONE"} for k in (
            "top", "bottom", "left", "right", "innerHorizontal", "innerVertical")}}}]}).execute()
    sheets.spreadsheets().values().clear(
        spreadsheetId=sheet_id, range=f"'{PLAN}'!A{top}:{col(PL_HELPER - 1)}{last + 2}").execute()

    z = col(PL_HELPER)
    data = [{"range": f"'{PLAN}'!A{top}", "values": [["EXTRA DAYS · when a new joiner needs more time"]]},
            {"range": f"'{PLAN}'!A{PL_EXTRA_NOTE}", "values": [[
                "Pick the name and how many extra days: the dates fill in by themselves "
                "(working days after Day 10). Agree it with the supervisor first."]]}]
    data += [{"range": f"'{PLAN}'!{col(c1)}{PL_EXTRA_HEAD}", "values": [[h]]} for h, c1, _ in PL_EXTRA_COLS]
    for k in range(CAPACITY):
        r = PL_EXTRA_FIRST + k
        name, days, focus, agreed, comments = (keep[k] if k < len(keep) else ["", "", "", "", ""])
        data += [{"range": f"'{PLAN}'!A{r}", "values": [[name]]},
                 {"range": f"'{PLAN}'!C{r}", "values": [[str(days) if days != "" else ""]]},
                 {"range": f"'{PLAN}'!D{r}", "values": [[
                     f'=IF(OR(A{r}="",C{r}=""),"",IF(C{r}=1,TEXT(WORKDAY(${z}$1,1),"ddd dd mmm"),'
                     f'TEXT(WORKDAY(${z}$1,1),"ddd dd mmm")&"  →  "&TEXT(WORKDAY(${z}$1,C{r}),"ddd dd mmm")))']]},
                 {"range": f"'{PLAN}'!G{r}", "values": [[focus]]},
                 {"range": f"'{PLAN}'!H{r}", "values": [[agreed]]},
                 {"range": f"'{PLAN}'!K{r}", "values": [[comments]]}]
    sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
        "valueInputOption": "USER_ENTERED", "data": data}).execute()

    req = [_merge(tab, top, 0, top, PL_EXTRA_LAST),
           _fmt(tab, top, 0, top, PL_EXTRA_LAST, bg=BLACK, bold=True, fg=WHITE, size=12),
           _merge(tab, PL_EXTRA_NOTE, 0, PL_EXTRA_NOTE, PL_EXTRA_LAST),
           {"repeatCell": {"range": _rng(tab, PL_EXTRA_NOTE, 0, PL_EXTRA_NOTE, PL_EXTRA_LAST),
                           "cell": {"userEnteredFormat": {"textFormat": {"italic": True, "foregroundColor": {
                               "red": 0.35, "green": 0.35, "blue": 0.35}}, "wrapStrategy": "WRAP"}},
                           "fields": "userEnteredFormat(textFormat,wrapStrategy)"}},
           _fmt(tab, PL_EXTRA_HEAD, 0, PL_EXTRA_HEAD, PL_EXTRA_LAST, bg=GREY, bold=True, center=True),
           {"setDataValidation": {"range": _rng(tab, PL_EXTRA_FIRST, 0, last, 0),
                                  "rule": {"condition": {"type": "ONE_OF_RANGE", "values": [
                                      {"userEnteredValue": f"='{INFO}'!$A${NJ_FIRST}:$A${NJ_FIRST + CAPACITY - 1}"}]},
                                      "showCustomUi": True, "strict": False}}},
           {"setDataValidation": {"range": _rng(tab, PL_EXTRA_FIRST, 2, last, 2),
                                  "rule": {"condition": {"type": "ONE_OF_LIST", "values": [
                                      {"userEnteredValue": str(n)} for n in range(1, 11)]},
                                      "showCustomUi": True, "strict": True}}},
           _fmt(tab, PL_EXTRA_FIRST, 2, last, 5, center=True),
           _fmt(tab, PL_EXTRA_FIRST, 6, last, PL_EXTRA_LAST, wrap=True),
           _border(tab, PL_EXTRA_HEAD, 0, last, PL_EXTRA_LAST)]
    for _, c1, c2 in PL_EXTRA_COLS:
        if c2 > c1:
            req += [_merge(tab, PL_EXTRA_HEAD, c1, PL_EXTRA_HEAD, c2),
                    {"mergeCells": {"range": _rng(tab, PL_EXTRA_FIRST, c1, last, c2), "mergeType": "MERGE_ROWS"}}]
    req.append({"repeatCell": {"range": _rng(tab, top, 0, last, PL_EXTRA_LAST),
                               "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE"}},
                               "fields": "userEnteredFormat.verticalAlignment"}})
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()


def _ensure_plan_tab(sheets, sheet_id: str, entry: dict) -> int:
    """Creates the Tab 2 skeleton once (also for class sheets made before Tab 2 existed), and
    upgrades tabs built with an older layout, keeping the trainer's Extra days entries."""
    tab = entry.get("plan_tab")
    layout = entry.get("plan_layout", 1)
    if tab is not None and layout == PL_LAYOUT:
        return tab
    keep = []
    if tab is None:
        r = sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [{"addSheet": {
            "properties": {"title": PLAN, "index": 1, "gridProperties": {
                "rowCount": PL_EXTRA_FIRST + CAPACITY + 3, "columnCount": PL_COLS}}}}]}).execute()
        tab = r["replies"][0]["addSheet"]["properties"]["sheetId"]
    else:
        keep = _extra_rows_old(sheets, sheet_id)
        grid = next(s["properties"]["gridProperties"] for s in sheets.spreadsheets().get(
            spreadsheetId=sheet_id, fields="sheets.properties").execute()["sheets"]
            if s["properties"]["sheetId"] == tab)
        req = [_cols(tab, 16, 17, hiddenByUser=False)]
        if grid["columnCount"] < PL_COLS:
            req.append({"appendDimension": {"sheetId": tab, "dimension": "COLUMNS",
                                            "length": PL_COLS - grid["columnCount"]}})
        if grid["rowCount"] < PL_EXTRA_FIRST + CAPACITY + 3:
            req.append({"appendDimension": {"sheetId": tab, "dimension": "ROWS",
                                            "length": PL_EXTRA_FIRST + CAPACITY + 3 - grid["rowCount"]}})
        sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()
        if layout < 2:
            sheets.spreadsheets().values().clear(spreadsheetId=sheet_id, range=f"'{PLAN}'!Q1").execute()
    _build_extra(sheets, sheet_id, tab, keep)
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
        _cols(tab, PL_HELPER, PL_HELPER + 1, hiddenByUser=True)]}).execute()
    entry["plan_tab"], entry["plan_layout"] = tab, PL_LAYOUT
    return tab


def _border(tab, r1, c1, r2, c2):
    line = {"style": "SOLID", "color": {"red": 0.6, "green": 0.6, "blue": 0.6}}
    return {"updateBorders": {"range": _rng(tab, r1, c1, r2, c2), "top": line, "bottom": line,
                              "left": line, "right": line, "innerHorizontal": line, "innerVertical": line}}


def _done_ticks(sheets, sheet_id) -> set[tuple[int, str]]:
    """Ticked 'Done' boxes as (day, time), so a refresh keeps them."""
    out = set()
    for w in range(2):
        top = PL_WEEK1 + w * PL_WEEK_SPAN
        rng = f"'{PLAN}'!A{top + 3}:{col(PL_LAST_COL)}{top + 2 + PL_ROWS}"
        rows = sheets.spreadsheets().values().get(spreadsheetId=sheet_id, range=rng,
                                                  valueRenderOption="UNFORMATTED_VALUE").execute().get("values", [])
        for row in rows:
            for i in range(5):
                c = i * PL_DAY_STEP
                if len(row) > c + 3 and row[c + 3] is True:
                    out.add((w * 5 + i + 1, row[c]))
    return out


def refresh_training_plan(class_key: str) -> None:
    """(Re)writes the week blocks from the class's current hires (Tab 1 brands) and start date.
    Keeps ticked 'Done' boxes. Never touches the Extra days table."""
    reg = _registry()
    entry = reg["classes"][class_key]
    sheet_id = entry["id"]
    sheets, _ = _services()
    old_layout = entry.get("plan_tab") is not None and entry.get("plan_layout") == PL_LAYOUT
    ticks = _done_ticks(sheets, sheet_id) if old_layout else set()
    tab = _ensure_plan_tab(sheets, sheet_id, entry)
    _save_registry(reg)

    brands = [r[0] for r in sheets.spreadsheets().values().get(
        spreadsheetId=sheet_id, range=f"'{INFO}'!C{NJ_FIRST}:C{NJ_FIRST + CAPACITY - 1}"
    ).execute().get("values", []) if r and r[0].strip()]
    plan = plan_for_class(brands or ["Both"])
    dates = training_days(datetime.date.fromisoformat(entry["start"])) if entry.get("start") else None
    title = sheets.spreadsheets().get(spreadsheetId=sheet_id, fields="properties.title").execute()["properties"]["title"]
    mix = ", ".join(sorted(set(brands))) or "no hires yet"
    colour_of = dict(PLAN_COLOURS)
    last_row = PL_EXTRA - 2

    grid = [["" for _ in range(PL_LAST_COL + 1)] for _ in range(PL_EXTRA - 1)]
    grid[0][0] = f"{title} · Training plan"
    grid[1][0] = (f"Standard 10-day plan for this class (brands: {mix}). It updates by itself when a hire is "
                  "added. Tick Done when a session happened. A hire needs more time? Use EXTRA DAYS at the bottom.")
    grid[PL_LEGEND - 1][0] = "Colour legend:"
    for i, (label, _) in enumerate(PLAN_COLOURS):
        grid[PL_LEGEND - 1][1 + 2 * i] = label

    req = [{"unmergeCells": {"range": _rng(tab, 1, 0, last_row, PL_COLS - 2)}},
           {"repeatCell": {"range": _rng(tab, 1, 0, last_row, PL_COLS - 2),
                           "cell": {"userEnteredFormat": {}}, "fields": "userEnteredFormat"}},
           {"setDataValidation": {"range": _rng(tab, 1, 0, last_row, PL_COLS - 2)}},
           {"updateBorders": {"range": _rng(tab, 1, 0, last_row, PL_COLS - 2),
                              **{k: {"style": "NONE"} for k in ("top", "bottom", "left", "right",
                                                                "innerHorizontal", "innerVertical")}}},
           _fmt(tab, 1, 0, 1, PL_LAST_COL, bold=True, size=16),
           _fmt(tab, PL_LEGEND, 0, PL_LEGEND, 0, bold=True)]
    for i, (_, colour) in enumerate(PLAN_COLOURS):
        req.append(_fmt(tab, PL_LEGEND, 1 + 2 * i, PL_LEGEND, 1 + 2 * i, bg=colour, center=True))
    # column widths: Time | Session | Guidelines | Done | spacer
    for i in range(5):
        c = i * PL_DAY_STEP
        req += [_cols(tab, c, c + 1, pixelSize=95), _cols(tab, c + 1, c + 2, pixelSize=240),
                _cols(tab, c + 2, c + 3, pixelSize=105), _cols(tab, c + 3, c + 4, pixelSize=48)]
        if i < 4:
            req.append(_cols(tab, c + 4, c + 5, pixelSize=14))
    ticked, linked = [], []
    try:
        import decks
        deck_url = decks.deck_links()
    except Exception:
        deck_url = {}
    for w in range(2):
        top = PL_WEEK1 + w * PL_WEEK_SPAN
        for i in range(5):
            d = w * 5 + i + 1
            c = i * PL_DAY_STEP
            sessions = plan.get(d, [])[:PL_ROWS]
            grid[top - 1][c] = f"Day {d} · Week {w + 1}"
            grid[top][c] = dates[d - 1].strftime("%A, %d %B") if dates else "date set by the first hire"
            grid[top + 1][c:c + 4] = ["Time", "Session", "Guidelines", "Done"]
            req += [_merge(tab, top, c, top, c + 3),
                    _fmt(tab, top, c, top, c + 3, bg=BLACK, bold=True, fg=WHITE, size=12, center=True),
                    _merge(tab, top + 1, c, top + 1, c + 3),
                    _fmt(tab, top + 1, c, top + 1, c + 3, bg=GREY, bold=True, center=True),
                    _fmt(tab, top + 2, c, top + 2, c + 3, bg=GREY, bold=True, size=9, center=True)]
            for j, s in enumerate(sessions):
                r = top + 3 + j
                bg = colour_of[s["kind"]]
                if s["kind"] == "Break":
                    grid[r - 1][c:c + 4] = [s["time"], s["text"].upper(), "", ""]
                    req += [_merge(tab, r, c + 1, r, c + 3),
                            _fmt(tab, r, c, r, c + 3, bg=bg, bold=True, center=True)]
                else:
                    grid[r - 1][c:c + 4] = [s["time"], s["text"], s["ref"], (d, s["time"]) in ticks]
                    dk = decks.key_for_session(s["text"]) if deck_url else None
                    if dk in deck_url:                              # session name opens its deck
                        linked.append((r, c + 1, s["text"], deck_url[dk]))
                    req += [_fmt(tab, r, c, r, c, bg=bg, center=True),
                            _fmt(tab, r, c + 1, r, c + 1, bg=bg, bold=True, wrap=True),
                            _fmt(tab, r, c + 2, r, c + 3, bg=bg, wrap=True, center=True)]
                    ticked.append(_checkbox(tab, r, c + 3, r, c + 3))
            if sessions:
                req.append(_border(tab, top + 2, c, top + 2 + len(sessions), c + 3))
    req.append({"repeatCell": {"range": _rng(tab, PL_WEEK1, 0, last_row, PL_LAST_COL),
                               "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE"}},
                               "fields": "userEnteredFormat.verticalAlignment"}})
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req + ticked}).execute()
    sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
        "valueInputOption": "RAW", "data": [{"range": f"'{PLAN}'!A1", "values": grid}]}).execute()
    if linked:
        sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
            {"updateCells": {"range": _rng(tab, r, c, r, c), "fields": "userEnteredValue,textFormatRuns",
                             "rows": [{"values": [{"userEnteredValue": {"stringValue": text + "  ↗"},
                                                   "textFormatRuns": [{"startIndex": 0, "format": {
                                                       "link": {"uri": url}}}]}]}]}}
            for r, c, text, url in linked]}).execute()
    if dates:
        sheets.spreadsheets().values().update(
            spreadsheetId=sheet_id, range=f"'{PLAN}'!{col(PL_HELPER)}1", valueInputOption="USER_ENTERED",
            body={"values": [[dates[-1].isoformat()]]}).execute()
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
        {"autoResizeDimensions": {"dimensions": {"sheetId": tab, "dimension": "ROWS",
                                                 "startIndex": PL_WEEK1 - 1, "endIndex": PL_EXTRA - 1}}}]}).execute()
    refresh_materials(class_key)


# ================= Tab 3: Results =================
# 1) SCORES: assessments as %, final score + status (Ready to go live / On track / Needs support).
# 2) WEEK 1 and WEEK 2: calls and cases per day, one example of each, 4 ratings (punctuality is
#    automatic from Tab 1 attendance), weekly comments and a "supervisor read" tick.
# Names come from Tab 1 by formula, so nothing to fill per hire.
RES = "Results"
RES_LAYOUT = 2
SC_TITLE, SC_HEAD, SC_FIRST = 3, 4, 5                       # rows 5..16
WK_SPAN = 3 + CAPACITY + 1                                  # title, group, head, rows, gap
WK1 = SC_FIRST + CAPACITY + 1                               # 18
GD_TITLE = WK1 + 2 * WK_SPAN                                # 50
# columns: A name · B-F calls D1-5 · G example call · H-L cases D1-5 · M example case ·
#          N knowledge · O attitude · P punctuality · Q language · R comments · S supervisor read
RS_WIDTHS = [210] + [50] * 5 + [120] + [50] * 5 + [115, 150, 150, 120, 175, 380, 95]
RS_LAST = len(RS_WIDTHS) - 1                                # S
SC_COLS = [("Name", 0, 0), ("Week 1 quiz (Day 5)", 1, 3), ("Tools & processes (Day 10)", 4, 6),
           ("Brand assessment (Day 10)", 7, 9), ("Final score", 10, 12), ("Status", 13, 13),
           ("Comments", 14, RS_LAST)]
RATING = ["Above expectations", "Meets expectations", "Below expectations"]
LANGUAGE = ["Fluent", "Good: small gaps", "Needs support"]
RED = {"red": 0.96, "green": 0.73, "blue": 0.73}
ORANGE = {"red": 0.99, "green": 0.84, "blue": 0.6}
GREEN = {"red": 0.73, "green": 0.9, "blue": 0.73}
LIGHT_GREEN = {"red": 0.87, "green": 0.95, "blue": 0.85}
GUIDE = [
    ("SCORING", None),
    ("86–100% · Ready to go live", GREEN, "Ready to take contacts with buddy support."),
    ("76–85% · On track", ORANGE, "Pick 1–2 focus areas for the first weeks with the buddy."),
    ("0–75% · Needs support", RED, "Talk to the supervisor and consider EXTRA DAYS (Training plan tab)."),
    ("How to score", None, "1 point per correct answer. Questions with several right answers: 0.5 points if at "
                           "least one right option was picked. Type the result as a percentage (e.g. 82%)."),
    ("WEEKLY FEEDBACK GUIDE", None),
    ("Always", None, "Sign and date every comment, e.g. (Trainer name, 04 Dec). Fill the week on its last day."),
    ("Knowledge retention", None, "Keeping up with the content? Paying attention, asking good questions?"),
    ("Motivation / attitude", None, "Eager to learn? Positive with the group? Or creating friction? Give an example in Comments."),
    ("Punctuality", None, "Automatic: counts the L (late) marks in the attendance on Class info."),
    ("Language level", None, "Can they understand, speak and write the support language at customer level?"),
    ("Comments", None, "Strengths, focus areas and the support they need, written so the supervisor can act on it."),
    ("Supervisor read", None, "The supervisor ticks it once they've read the week's feedback."),
]


def _cf(rng, formula, colour):
    return {"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [rng], "booleanRule": {
        "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]},
        "format": {"backgroundColor": colour}}}}}


def _dropdown(tab, r1, c, r2, options):
    return {"setDataValidation": {"range": _rng(tab, r1, c, r2, c), "rule": {
        "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": o} for o in options]},
        "showCustomUi": True, "strict": True}}}


def _ensure_results_tab(sheets, sheet_id: str, entry: dict) -> int:
    if entry.get("results_tab") is not None and entry.get("results_layout") == RES_LAYOUT:
        return entry["results_tab"]
    if entry.get("results_tab") is not None:        # old layout (only ever built empty) -> replace
        for s in sheets.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties").execute()["sheets"]:
            if s["properties"]["title"] == RES:
                sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
                    {"deleteSheet": {"sheetId": s["properties"]["sheetId"]}}]}).execute()
    title = sheets.spreadsheets().get(spreadsheetId=sheet_id, fields="properties.title").execute()["properties"]["title"]
    r = sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [{"addSheet": {
        "properties": {"title": RES, "index": 2, "gridProperties": {
            "rowCount": GD_TITLE + len(GUIDE) + 3, "columnCount": RS_LAST + 1}}}}]}).execute()
    tab = r["replies"][0]["addSheet"]["properties"]["sheetId"]
    last_sc = SC_FIRST + CAPACITY - 1

    def name_f(k):
        n = NJ_FIRST + k
        return f"=IF('{INFO}'!A{n}=\"\",\"\",'{INFO}'!A{n})"

    data = [{"range": f"'{RES}'!A1", "values": [[f"{title} · Results"]]},
            {"range": f"'{RES}'!A2", "values": [["Type scores as %, everything coloured fills in by itself. "
                                                  "Fill each week on its last day. Guide at the bottom."]]},
            {"range": f"'{RES}'!A{SC_TITLE}", "values": [["SCORES · assessments"]]}]
    data += [{"range": f"'{RES}'!{col(c1)}{SC_HEAD}", "values": [[h]]} for h, c1, _ in SC_COLS]
    for k in range(CAPACITY):
        r_ = SC_FIRST + k
        data += [{"range": f"'{RES}'!A{r_}", "values": [[name_f(k)]]},
                 {"range": f"'{RES}'!K{r_}", "values": [[f'=IF(COUNT(B{r_},E{r_},H{r_})=0,"",AVERAGE(B{r_},E{r_},H{r_}))']]},
                 {"range": f"'{RES}'!N{r_}", "values": [[f'=IF(K{r_}="","",IF(K{r_}<0.76,"Needs support",'
                                                          f'IF(K{r_}<0.86,"On track","Ready to go live")))']]}]
    for w in range(2):
        top = WK1 + w * WK_SPAN
        d0 = w * 5
        data += [{"range": f"'{RES}'!A{top}", "values": [[f"WEEK {w + 1} · training days {d0 + 1}–{d0 + 5}"]]},
                 {"range": f"'{RES}'!B{top + 1}", "values": [["Calls handled"]]},
                 {"range": f"'{RES}'!H{top + 1}", "values": [["Cases handled"]]},
                 {"range": f"'{RES}'!A{top + 2}", "values": [[
                     "Name", *[f"Day {d0 + i + 1}" for i in range(5)], "Example call (link)",
                     *[f"Day {d0 + i + 1}" for i in range(5)], "Example case #", "Knowledge retention",
                     "Motivation / attitude", "Punctuality (auto)", "Language level", "Comments", "Supervisor read"]]}]
        for k in range(CAPACITY):
            r_, at = top + 3 + k, AT_FIRST + k
            days = f"'{INFO}'!{col(1 + d0)}{at}:{col(5 + d0)}{at}"
            data += [{"range": f"'{RES}'!A{r_}", "values": [[name_f(k)]]},
                     {"range": f"'{RES}'!P{r_}", "values": [[
                         f'=IF(A{r_}="","",IF(COUNTIF({days},"L")=0,"Never late","Late "&COUNTIF({days},"L")&"×"))']]}]
    for i, g in enumerate(GUIDE):
        row = GD_TITLE + 1 + i
        data.append({"range": f"'{RES}'!A{row}", "values": [[g[0]]]})
        if len(g) > 2:
            data.append({"range": f"'{RES}'!B{row}", "values": [[g[2]]]})
    data.append({"range": f"'{RES}'!A{GD_TITLE}", "values": [["SCORING SYSTEM + WEEKLY FEEDBACK GUIDE"]]})
    sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
        "valueInputOption": "USER_ENTERED", "data": data}).execute()

    req = [_fmt(tab, 1, 0, 1, RS_LAST, bold=True, size=16),
           {"repeatCell": {"range": _rng(tab, 2, 0, 2, 0), "cell": {"userEnteredFormat": {"textFormat": {
               "italic": True, "foregroundColor": {"red": 0.35, "green": 0.35, "blue": 0.35}}}},
               "fields": "userEnteredFormat.textFormat"}}]
    # --- scores
    req += _section(tab, SC_TITLE, RS_LAST, "")
    req += [_fmt(tab, SC_HEAD, 0, SC_HEAD, RS_LAST, bg=GREY, bold=True, center=True, wrap=True),
            _fmt(tab, SC_FIRST, 0, last_sc, 0, bg=GREY),
            _fmt(tab, SC_FIRST, 1, last_sc, 13, center=True),
            _fmt(tab, SC_FIRST, 10, last_sc, 13, bold=True),
            _fmt(tab, SC_FIRST, 14, last_sc, RS_LAST, wrap=True)]
    for h, c1, c2 in SC_COLS:
        if c2 > c1:
            req += [_merge(tab, SC_HEAD, c1, SC_HEAD, c2),
                    {"mergeCells": {"range": _rng(tab, SC_FIRST, c1, last_sc, c2), "mergeType": "MERGE_ROWS"}}]
    for c in (1, 4, 7, 10):
        req.append({"repeatCell": {"range": _rng(tab, SC_FIRST, c, last_sc, c),
                                   "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0%"}}},
                                   "fields": "userEnteredFormat.numberFormat"}})
        rng = _rng(tab, SC_FIRST, c, last_sc, c + 2)
        L = f"{col(c)}{SC_FIRST}"
        req += [_cf(rng, f"=AND(ISNUMBER(${L[0]}{SC_FIRST}),${L[0]}{SC_FIRST}<0.76)", RED),
                _cf(rng, f"=AND(ISNUMBER(${L[0]}{SC_FIRST}),${L[0]}{SC_FIRST}>=0.76,${L[0]}{SC_FIRST}<0.86)", ORANGE),
                _cf(rng, f"=AND(ISNUMBER(${L[0]}{SC_FIRST}),${L[0]}{SC_FIRST}>=0.86)", GREEN)]
        if c != 10:
            req.append({"setDataValidation": {"range": _rng(tab, SC_FIRST, c, last_sc, c), "rule": {
                "condition": {"type": "NUMBER_BETWEEN", "values": [{"userEnteredValue": "0"}, {"userEnteredValue": "1"}]},
                "inputMessage": "Type the score as a percentage, e.g. 82%", "strict": True}}})
    st = _rng(tab, SC_FIRST, 13, last_sc, 13)
    req += [_cf(st, f'=$N{SC_FIRST}="Needs support"', RED), _cf(st, f'=$N{SC_FIRST}="On track"', ORANGE),
            _cf(st, f'=$N{SC_FIRST}="Ready to go live"', GREEN),
            _border(tab, SC_HEAD, 0, last_sc, RS_LAST)]
    # --- weeks
    for w in range(2):
        top = WK1 + w * WK_SPAN
        first, last = top + 3, top + 2 + CAPACITY
        req += _section(tab, top, RS_LAST, "")
        req += [_merge(tab, top + 1, 1, top + 1, 5), _merge(tab, top + 1, 7, top + 1, 11),
                _fmt(tab, top + 1, 0, top + 1, RS_LAST, bg=GREY, bold=True, center=True),
                _fmt(tab, top + 2, 0, top + 2, RS_LAST, bg=GREY, bold=True, center=True, wrap=True, size=9),
                _fmt(tab, first, 0, last, 0, bg=GREY),
                _fmt(tab, first, 1, last, 16, center=True),
                _fmt(tab, first, 17, last, 17, wrap=True),
                _fmt(tab, first, RS_LAST, last, RS_LAST, center=True),
                _dropdown(tab, first, 13, last, RATING), _dropdown(tab, first, 14, last, RATING),
                _dropdown(tab, first, 16, last, LANGUAGE),
                _checkbox(tab, first, RS_LAST, last, RS_LAST),
                _border(tab, top + 1, 0, last, RS_LAST)]
        for c in (1, 7):                                       # calls / cases: whole numbers
            req.append({"setDataValidation": {"range": _rng(tab, first, c, last, c + 4), "rule": {
                "condition": {"type": "NUMBER_GREATER_THAN_EQ", "values": [{"userEnteredValue": "0"}]},
                "inputMessage": "How many that day (0 is fine)", "strict": True}}})
        for c in (13, 14, 16):
            rng = _rng(tab, first, c, last, c)
            L = col(c)
            req += [_cf(rng, f'=OR(${L}{first}="Above expectations",${L}{first}="Fluent")', GREEN),
                    _cf(rng, f'=OR(${L}{first}="Meets expectations",${L}{first}="Good: small gaps")', LIGHT_GREEN),
                    _cf(rng, f'=OR(${L}{first}="Below expectations",${L}{first}="Needs support")', RED)]
        pr = _rng(tab, first, 15, last, 15)
        req += [_cf(pr, f'=$P{first}="Never late"', GREEN), _cf(pr, f'=$P{first}="Late 1×"', ORANGE),
                _cf(pr, f'=LEFT($P{first},4)="Late"', RED)]
    # --- guide
    req += _section(tab, GD_TITLE, RS_LAST, "")
    for i, g in enumerate(GUIDE):
        row = GD_TITLE + 1 + i
        req.append(_merge(tab, row, 1, row, RS_LAST))
        if len(g) == 2:
            req.append(_fmt(tab, row, 0, row, RS_LAST, bg=GREY, bold=True))
        else:
            req += [_fmt(tab, row, 0, row, 0, bg=g[1], bold=True, wrap=True),
                    _fmt(tab, row, 1, row, RS_LAST, wrap=True)]
    req += [_border(tab, GD_TITLE + 1, 0, GD_TITLE + len(GUIDE), RS_LAST),
            {"repeatCell": {"range": _rng(tab, 1, 0, GD_TITLE + len(GUIDE), RS_LAST),
                            "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE"}},
                            "fields": "userEnteredFormat.verticalAlignment"}}]
    for i, w in enumerate(RS_WIDTHS):
        req.append(_cols(tab, i, i + 1, pixelSize=w))
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()
    entry["results_tab"], entry["results_layout"] = tab, RES_LAYOUT
    return tab


def ensure_results(class_key: str) -> None:
    reg = _registry()
    entry = reg["classes"][class_key]
    sheets, _ = _services()
    _ensure_results_tab(sheets, entry["id"], entry)
    _save_registry(reg)


# ================= Tab 4: Training materials =================
# One row per deck in the catalogue (decks.py): day, session, link, match check, guidelines used.
# Rebuilt with the training plan, so a new deck shows up in every class sheet.
MAT = "Training materials"
MT_HEAD, MT_FIRST = 4, 5
MT_COLS = [("Day", 60), ("Session", 340), ("Deck", 130), ("Match check vs Guidelines", 190),
           ("Guidelines used", 330), ("Status", 90)]


def refresh_materials(class_key: str) -> None:
    import decks
    reg = _registry()
    entry = reg["classes"][class_key]
    sheet_id = entry["id"]
    sheets, _ = _services()
    cat = decks.catalogue()
    built = decks._registry().get("decks", {})
    last = MT_FIRST + len(cat) - 1
    ncol = len(MT_COLS) - 1
    tab = entry.get("materials_tab")
    if tab is None:
        r = sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [{"addSheet": {
            "properties": {"title": MAT, "index": 3, "gridProperties": {"rowCount": last + 5, "columnCount": ncol + 1}}}}]}).execute()
        tab = entry["materials_tab"] = r["replies"][0]["addSheet"]["properties"]["sheetId"]
        _save_registry(reg)
    rows = [[f"Day {c['day']}", c["session"] + ("" if c["for"] == "All" else f"  ({c['for']})"),
             "", built[c["key"]]["check"] if c["key"] in built else "",
             built[c["key"]]["guidelines"] if c["key"] in built else "",
             "Ready" if c["key"] in built else "To do"] for c in cat]
    sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={"valueInputOption": "RAW", "data": [
        {"range": f"'{MAT}'!A1", "values": [["Training materials"], [
            "Every deck is written from the Nimbo Guidelines and checked against them. Click a deck to open it. "
            "Guideline changed? Re-check the decks that use it."]]},
        {"range": f"'{MAT}'!A{MT_HEAD}", "values": [[h for h, _ in MT_COLS]] + rows}]}).execute()
    req = [_fmt(tab, 1, 0, 1, ncol, bold=True, size=16),
           {"repeatCell": {"range": _rng(tab, 2, 0, 2, 0), "cell": {"userEnteredFormat": {"textFormat": {
               "italic": True, "foregroundColor": {"red": 0.35, "green": 0.35, "blue": 0.35}}}},
               "fields": "userEnteredFormat.textFormat"}},
           _fmt(tab, MT_HEAD, 0, MT_HEAD, ncol, bg=BLACK, bold=True, fg=WHITE, center=True),
           _fmt(tab, MT_FIRST, 0, last, 0, center=True),
           _fmt(tab, MT_FIRST, 1, last, 1, bold=True, wrap=True),
           _fmt(tab, MT_FIRST, 2, last, 3, center=True),
           _fmt(tab, MT_FIRST, 4, last, 4, wrap=True),
           _fmt(tab, MT_FIRST, ncol, last, ncol, bold=True, center=True),
           _border(tab, MT_HEAD, 0, last, ncol),
           {"repeatCell": {"range": _rng(tab, MT_FIRST, 0, last, ncol), "cell": {"userEnteredFormat": {
               "verticalAlignment": "MIDDLE"}}, "fields": "userEnteredFormat.verticalAlignment"}}]
    for i, c in enumerate(cat):
        r_ = MT_FIRST + i
        done = c["key"] in built
        req.append(_fmt(tab, r_, ncol, r_, ncol, bg=GREEN if done else GREY))
        if done:
            req.append({"updateCells": {"range": _rng(tab, r_, 2, r_, 2), "fields": "userEnteredValue,textFormatRuns",
                                        "rows": [{"values": [{"userEnteredValue": {"stringValue": "Open deck ↗"},
                                                              "textFormatRuns": [{"startIndex": 0, "format": {
                                                                  "link": {"uri": built[c["key"]]["url"]}}}]}]}]}})
    for i, (_, w) in enumerate(MT_COLS):
        req.append(_cols(tab, i, i + 1, pixelSize=w))
    sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": req}).execute()


def note_hire(class_key: str, name: str, note: str) -> None:
    """Appends a note to the hire's Comments cell (Class info, column K). Text is written RAW."""
    entry = _registry()["classes"][class_key]
    sheets, _ = _services()
    rng = f"'{INFO}'!A{NJ_FIRST}:K{NJ_FIRST + CAPACITY - 1}"
    rows = sheets.spreadsheets().values().get(spreadsheetId=entry["id"], range=rng).execute().get("values", [])
    for i, r in enumerate(rows):
        if r and r[0] == name:
            old = r[10] if len(r) > 10 else ""
            sheets.spreadsheets().values().update(
                spreadsheetId=entry["id"], range=f"'{INFO}'!K{NJ_FIRST + i}", valueInputOption="RAW",
                body={"values": [[(old + " " + note).strip()]]}).execute()
            return
    raise ValueError(f"{name} not found in {class_key}")


def mark_requested(class_key: str, slot: int, tickets: list[tuple[str, str, str]]) -> None:
    """Writes each Jira key (linked) in the hire's access checklist row and ticks 'Requested'."""
    entry = _registry()["classes"][class_key]
    sheets, _ = _services()
    tab, row = entry["info_tab"], AC_FIRST + slot - 1
    cols = {tool: (c, jira) for tool, _, jira, c in _tool_columns()[0]}
    req = []
    for tool, key, link in tickets:
        if tool not in cols:
            continue
        c, jira = cols[tool]
        if jira:      # IT tool: Jira # (linked) + Requested
            req.append({"updateCells": {"range": _rng(tab, row, c, row, c + 1),
                                        "fields": "userEnteredValue,textFormatRuns",
                                        "rows": [{"values": [
                                            {"userEnteredValue": {"stringValue": key},
                                             "textFormatRuns": [{"startIndex": 0, "format": {"link": {"uri": link}}}]},
                                            {"userEnteredValue": {"boolValue": True}}]}]}})
        else:         # brand tool: Requested (+ a note with the ticket link)
            req.append({"updateCells": {"range": _rng(tab, row, c, row, c), "fields": "userEnteredValue,note",
                                        "rows": [{"values": [{"userEnteredValue": {"boolValue": True},
                                                              "note": f"Brand ticket {key}: {link}"}]}]}})
    if req:
        sheets.spreadsheets().batchUpdate(spreadsheetId=entry["id"], body={"requests": req}).execute()
