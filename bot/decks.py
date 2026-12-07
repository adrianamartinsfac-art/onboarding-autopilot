"""Builds the Nimbo training decks in Google Slides from content/decks/*.json.

The deck text is written FROM the Guidelines (every fact carries its source ids) and must pass
deck_check.py before it's built. Each slide shows its sources in the footer; speaker notes hold
the trainer tips + the full source text.

Run:  .venv/bin/python decks.py ../content/decks/09-refunds.json
Rebuilding keeps the same file + link (the slides are replaced). Registry: data/decks.json.
Permission: drive.file (the bot only sees files it created). Decks live in
"Nimbo onboardings/Training decks".
"""

import json
import secrets
import sys
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import deck_check
import google_sheets as gs

HERE = Path(__file__).resolve().parent
REGISTRY = HERE / "data" / "decks.json"
W, H = 720, 405                                    # 16:9 in points

INK = (0.114, 0.106, 0.149)
WHITE = (1, 1, 1)
SOFT = (0.961, 0.953, 0.937)
MUTED = (0.45, 0.45, 0.5)
ACCENT = (0.231, 0.357, 0.663)                     # strong "Theory" blue
THEORY = (0.79, 0.87, 0.97)                        # plan legend colours
HANDS_ON = (0.99, 0.88, 0.75)
HEAD_FONT, BODY_FONT = "Poppins", "Inter"
LABELS = {"OV": "Overview", "GL": "Guidelines", "TP": "Template", "CL": "Checklist",
          "NH": "New hire setup", "DT": "Daily tip"}


def rgb(c):
    return {"rgbColor": {"red": c[0], "green": c[1], "blue": c[2]}}


def pt(v):
    return {"magnitude": v, "unit": "PT"}


class Slide:
    def __init__(self, sid):
        self.id, self.req, self.n = sid, [], 0

    def _oid(self):
        self.n += 1
        return f"{self.id}_{self.n}"

    def bg(self, c):
        self.req.append({"updatePageProperties": {"objectId": self.id, "pageProperties": {
            "pageBackgroundFill": {"solidFill": {"color": rgb(c)}}}, "fields": "pageBackgroundFill.solidFill.color"}})

    def box(self, x, y, w, h, fill, shape="ROUND_RECTANGLE"):
        oid = self._oid()
        self.req += [{"createShape": {"objectId": oid, "shapeType": shape, "elementProperties": {
            "pageObjectId": self.id, "size": {"width": pt(w), "height": pt(h)},
            "transform": {"scaleX": 1, "scaleY": 1, "translateX": x, "translateY": y, "unit": "PT"}}}},
            {"updateShapeProperties": {"objectId": oid, "shapeProperties": {
                "shapeBackgroundFill": {"solidFill": {"color": rgb(fill)}},
                "outline": {"propertyState": "NOT_RENDERED"}},
                "fields": "shapeBackgroundFill.solidFill.color,outline.propertyState"}}]
        return oid

    def text(self, x, y, w, h, txt, size, colour=INK, bold=False, font=BODY_FONT, bullets=False,
             align="START", valign="TOP", into=None):
        oid = into or self._oid()
        if not into:
            self.req.append({"createShape": {"objectId": oid, "shapeType": "TEXT_BOX", "elementProperties": {
                "pageObjectId": self.id, "size": {"width": pt(w), "height": pt(h)},
                "transform": {"scaleX": 1, "scaleY": 1, "translateX": x, "translateY": y, "unit": "PT"}}}})
        self.req += [
            {"insertText": {"objectId": oid, "text": txt}},
            {"updateTextStyle": {"objectId": oid, "style": {
                "fontFamily": font, "fontSize": pt(size), "bold": bold,
                "foregroundColor": {"opaqueColor": rgb(colour)}},
                "fields": "fontFamily,fontSize,bold,foregroundColor"}},
            {"updateParagraphStyle": {"objectId": oid, "style": {"alignment": align, "spaceBelow": pt(6),
                                                                 "lineSpacing": 112},
                                      "fields": "alignment,spaceBelow,lineSpacing"}},
            {"updateShapeProperties": {"objectId": oid, "shapeProperties": {"contentAlignment": valign},
                                       "fields": "contentAlignment"}}]
        if bullets:
            self.req.append({"createParagraphBullets": {"objectId": oid, "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}})
        return oid


def _sources_line(ids):
    out = []
    for i in ids:
        if ":" in i:
            k, v = i.split(":", 1)
            out.append(f"Golden rule {v}" if k == "OV" and v.isdigit() else
                       f"Checklist #{v}" if k == "CL" else f"{LABELS.get(k, k)}: {v}")
        else:
            out.append(i)
    return "Sources: " + " · ".join(dict.fromkeys(out))


def _slide_ids(s):
    ids = []
    for k in ("bullets", "steps", "rows"):
        for b in s.get(k, []):
            ids += b.get("src", [])
    return list(dict.fromkeys(ids))


def build_requests(spec, prefix):
    """Returns (requests, [(slide object id, notes text)])."""
    req, notes = [], []
    src = deck_check.load_sources()
    numbered = isinstance(spec["session"], int)
    kicker = f"NIMBO CUSTOMER CARE · DAY {spec['day']}" + (f" · SESSION {spec['session']}" if numbered else "")
    big_title = f"{spec['session']} · {spec['title']}" if numbered else spec["title"]
    total = len(spec["slides"])
    for n, s in enumerate(spec["slides"], 1):
        sl = Slide(f"{prefix}{n:02d}")
        req.append({"createSlide": {"objectId": sl.id, "insertionIndex": n - 1,
                                    "slideLayoutReference": {"predefinedLayout": "BLANK"}}})
        t = s["type"]
        if t == "title":
            sl.bg(INK)
            sl.box(40, 120, 70, 6, ACCENT, "RECTANGLE")
            sl.text(40, 92, 640, 24, kicker, 11, THEORY, bold=True)
            sl.text(40, 140, 640, 80, big_title, 48 if len(big_title) < 26 else 36, WHITE, bold=True, font=HEAD_FONT)
            sl.text(40, 222, 640, 40, spec["subtitle"], 20, (0.8, 0.8, 0.85))
            sl.text(40, 350, 640, 24, "Built from the Nimbo Guidelines · every fact checked against them", 10, MUTED)
        elif t == "section":
            sl.bg(INK)
            if s.get("number"):
                sl.text(40, 90, 200, 110, s["number"], 96, ACCENT, bold=True, font=HEAD_FONT)
            sl.text(40, 200, 640, 60, s["title"], 40, WHITE, bold=True, font=HEAD_FONT)
            if s.get("subtitle"):
                sl.text(40, 262, 640, 30, s["subtitle"], 18, THEORY)
        else:
            activity = t == "activity"
            sl.bg(HANDS_ON if activity else WHITE)
            top = 30
            if activity:
                sl.text(40, 24, 300, 20, "ACTIVITY", 12, ACCENT, bold=True)
                top = 42
            sl.text(40, top, 640, 50, s["title"], 26 if len(s["title"]) <= 38 else 20, INK, bold=True,
                    font=HEAD_FONT, valign="BOTTOM")
            sl.box(40, top + 52, 56, 4, ACCENT, "RECTANGLE")
            body_y = top + 70
            if t in ("bullets", "activity"):
                body = "\n".join(b["text"] for b in s["bullets"])
                size = 19 if len(body) < 200 else 17 if len(body) < 300 else 15 if len(body) < 420 else 13
                sl.text(40, body_y, 640, 362 - body_y, body, size, INK, bullets=True)
            elif t == "two_col":
                rows = s["rows"]
                cw = 312
                hh = 26
                sl.text(40, body_y, cw, hh, s["left_head"], 13, WHITE, bold=True,
                        into=sl.box(40, body_y, cw, hh, INK), valign="MIDDLE", align="CENTER")
                sl.text(368, body_y, cw, hh, s["right_head"], 13, WHITE, bold=True,
                        into=sl.box(368, body_y, cw, hh, INK), valign="MIDDLE", align="CENTER")
                rh = min(56, (362 - body_y - hh - 6) / len(rows) - 5)
                longest = max(max(len(r["left"]), len(r["right"])) for r in rows)
                size = 13 if longest < 80 else 12 if longest < 105 else 11 if longest < 140 else 10
                if len(rows) > 4:
                    size = min(size, 12)
                for i, r in enumerate(rows):
                    y = body_y + hh + 6 + i * (rh + 5)
                    sl.text(0, 0, 0, 0, r["left"], size, INK, into=sl.box(40, y, cw, rh, SOFT), valign="MIDDLE")
                    sl.text(0, 0, 0, 0, r["right"], size, INK, into=sl.box(368, y, cw, rh, THEORY), valign="MIDDLE")
            elif t == "steps":
                steps = s["steps"]
                gap = 12
                bw = (640 - gap * (len(steps) - 1)) / len(steps)
                many = len(steps) >= 5
                longest = max(len(z["text"]) for z in steps)
                for i, st in enumerate(steps):
                    x = 40 + i * (bw + gap)
                    sl.box(x, body_y, bw, 250, THEORY)
                    sl.text(x + 10, body_y + 10, bw - 20, 46, st["head"], 11 if many else 13, ACCENT, bold=True,
                            font=HEAD_FONT, valign="BOTTOM")
                    sl.text(x + 10, body_y + 64, bw - 20, 180, st["text"],
                            11 if many or longest > 120 else 12 if longest > 90 else 13, INK)
            ids = _slide_ids(s)
            if ids:
                sl.text(40, 372, 560, 22, _sources_line(ids), 8, MUTED)
            sl.text(620, 372, 60, 22, f"{n} / {total}", 8, MUTED, align="END")
        req += sl.req
        ids = _slide_ids(s)
        note = (s.get("notes", "") + ("\n\nSOURCES (Nimbo Guidelines):\n" +
                                      "\n".join(f"• [{i}] {src.get(i, '?')}" for i in ids) if ids else "")).strip()
        notes.append((sl.id, note))
    return req, notes


def _registry():
    return json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}


def _save(reg):
    REGISTRY.write_text(json.dumps(reg, indent=2))
    REGISTRY.chmod(0o600)


def build_deck(spec_path: str) -> str:
    spec = json.loads(Path(spec_path).read_text())
    creds = Credentials.from_authorized_user_info(json.loads(gs.TOKEN.read_text()))
    slides = build("slides", "v1", credentials=creds, cache_discovery=False)
    _, drive = gs._services()
    reg = _registry()
    key = str(spec["session"])
    title = f"Nimbo · {spec['session']} · {spec['title']}" if isinstance(spec["session"], int) else f"Nimbo · {spec['title']}"

    if "folder_id" not in reg:
        parent = gs._registry()["folder_id"]
        reg["folder_id"] = drive.files().create(fields="id", body={
            "name": "Training decks", "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent]}).execute()["id"]
    if key in reg.get("decks", {}):
        pid = reg["decks"][key]["id"]
        old = [p["objectId"] for p in slides.presentations().get(presentationId=pid).execute()["slides"]]
    else:
        pid = slides.presentations().create(body={"title": title}).execute()["presentationId"]
        drive.files().update(fileId=pid, addParents=reg["folder_id"], removeParents="root", fields="id").execute()
        old = [p["objectId"] for p in slides.presentations().get(presentationId=pid).execute()["slides"]]

    prefix = "n" + secrets.token_hex(3) + "_"
    req, notes = build_requests(spec, prefix)
    req += [{"deleteObject": {"objectId": o}} for o in old]
    slides.presentations().batchUpdate(presentationId=pid, body={"requests": req}).execute()
    drive.files().update(fileId=pid, body={"name": title}, fields="id").execute()

    # speaker notes
    pres = slides.presentations().get(presentationId=pid).execute()
    nreq = []
    by_id = dict(notes)
    for p in pres["slides"]:
        text = by_id.get(p["objectId"])
        nid = p["slideProperties"]["notesPage"]["notesProperties"]["speakerNotesObjectId"]
        if text:
            nreq.append({"insertText": {"objectId": nid, "text": text}})
    if nreq:
        slides.presentations().batchUpdate(presentationId=pid, body={"requests": nreq}).execute()

    url = f"https://docs.google.com/presentation/d/{pid}/edit"
    reg.setdefault("decks", {})[key] = {"id": pid, "url": url, "title": title,
                                        "check": check_summary(Path(spec_path)),
                                        "guidelines": guidelines_used(spec),
                                        "guidelines_full": guidelines_used(spec, short=False),
                                        "pages": [x["objectId"] for x in pres["slides"]]}
    _save(reg)
    return url


def store_page_ids() -> None:
    """Backfill each deck's slide ids, so links can open on an exact slide (#slide=id.<page>)."""
    creds = Credentials.from_authorized_user_info(json.loads(gs.TOKEN.read_text()))
    slides = build("slides", "v1", credentials=creds, cache_discovery=False)
    reg = _registry()
    for d in reg.get("decks", {}).values():
        pres = slides.presentations().get(presentationId=d["id"], fields="slides.objectId").execute()
        d["pages"] = [x["objectId"] for x in pres["slides"]]
    _save(reg)


def deck_links() -> dict[str, str]:
    """deck key ('9', 'bookmarks', 'aglaia'…) -> deck URL (used by the training plan)."""
    return {k: v["url"] for k, v in _registry().get("decks", {}).items()}




# ---------- the deck catalogue: every session that gets a deck ----------
# numbered sessions come from the training plan (content/trainers-guide/04-training-plan.csv);
# extra decks: key -> how the plan names the session
EXTRA_DECKS = {"bookmarks": "Bookmarks session", "aglaia": "Brand training: AGLAIA",
               "kairos": "Brand training: KAIROS"}


def catalogue() -> list[dict]:
    """[{key, day, session, for}] in plan order, one per deck."""
    import csv
    import re
    out, seen = [], set()
    plan = HERE.parent / "content" / "trainers-guide" / "04-training-plan.csv"
    for r in csv.DictReader(open(plan, newline="")):
        m = re.match(r"(\d+) ·", r["Session"])
        key = m.group(1) if m else next((k for k, v in EXTRA_DECKS.items() if r["Session"].startswith(v)), None)
        if key and key not in seen:
            seen.add(key)
            out.append({"key": key, "day": int(r["Day"].split()[1]), "session": r["Session"], "for": r["For"]})
    return out


def key_for_session(text: str):
    import re
    m = re.match(r"(\d+) ·", text)
    if m:
        return m.group(1)
    for k, v in EXTRA_DECKS.items():
        if v in text:
            return k
    return None


def guidelines_used(spec: dict, short=True) -> str:
    ids = []
    for s in spec["slides"]:
        ids += _slide_ids(s)
    ids = list(dict.fromkeys(ids))
    procs = sorted({i.split(".")[0] for i in ids if ":" not in i}, key=lambda p: int(p[1:]))
    groups = {k: [i.split(":", 1)[1] for i in ids if i.startswith(k + ":")] for k in LABELS}
    if short:
        parts = [" · ".join(procs)] if procs else []
        parts += [f"{LABELS[k]} ({len(v)})" for k, v in groups.items() if v]
        return " + ".join(parts)
    lines = [f"Processes: {', '.join(procs)}"] if procs else []
    lines += [f"{LABELS[k]}: {', '.join(('Golden rule ' if k == 'OV' else '#') + x if x.isdigit() else x for x in v)}"
              for k, v in groups.items() if v]
    return "\n".join(lines)


def check_summary(spec_path: Path) -> str:
    import datetime
    import re
    rep = spec_path.with_suffix(".check.md")
    if not rep.exists():
        return "Not checked"
    m = re.search(r"\*\*(\d+)/(\d+) sourced facts", rep.read_text())
    day = datetime.date.fromtimestamp(rep.stat().st_mtime).strftime("%d %b %Y")
    ok = m and m.group(1) == m.group(2)
    return f"{'✅' if ok else '❌'} {m.group(1)}/{m.group(2)} · {day}" if m else "Not checked"


if __name__ == "__main__":
    print(build_deck(sys.argv[1]))
    for k in gs._registry().get("classes", {}):          # every class sheet: plan links + materials tab
        gs.refresh_training_plan(k)
    print("class sheets updated")
