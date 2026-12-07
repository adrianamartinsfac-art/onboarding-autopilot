"""F2 + F17 Access requests: one Jira ticket per IT tool, opened by /new-hire.

Demo Jira (free): nimbo-hq.atlassian.net, project KAN ("Nimbo IT Access"). Nobody grants real
access: it shows the automation. Request texts come from the Trainer's Guide (New hire setup),
with the placeholders filled in. Keys in SECRETS.env (JIRA_SITE, JIRA_EMAIL, JIRA_TOKEN).
"""

import csv
import logging
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
SETUP_CSV = HERE.parent / "content" / "trainers-guide" / "02-new-hire-setup.csv"
PROJECT = "KAN"
log = logging.getLogger("jira")


def _secrets() -> dict:
    return dict(l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)


def requests_for(brand: str) -> list[dict]:
    """Every access request this hire needs: IT tools (Jira) + their brand's tools (Brand Contact).
    [{tool (sheet name), kind 'it'|'brand', type, team, text}]"""
    lines = SETUP_CSV.read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("Tool,"))
    out = []
    for r in csv.DictReader(lines[start:]):
        how, who = r.get("How to request") or "", r.get("Who gets it") or ""
        if not r.get("Tool") or "→" not in how:
            continue
        kind = "it" if "Jira" in how else "brand" if "Brand ticket" in how else None
        if kind is None:
            continue
        if kind == "brand" and not (brand == "Both" or who.startswith(brand)):
            continue                                    # e.g. a Kairos-only hire gets no Aglaia tools
        out.append({"tool": r["Tool"].split(" (")[0],   # "Google account (email, …)" -> "Google account"
                    "kind": kind, "type": how.split("→")[-1].strip().strip("'"),
                    "team": "IT" if kind == "it" else r["Granted by"], "text": r["Request text (copy this)"]})
    return out


def it_requests() -> list[tuple[str, str, str]]:
    return [(x["tool"], x["type"], x["text"]) for x in requests_for("Both") if x["kind"] == "it"]


def _fill(text: str, h: dict) -> str:
    for k, v in {"[Name]": h["name"], "[Start date]": h["start"].strftime("%a %d %b %Y"),
                 "[Supervisor]": h["supervisor"], "[work email]": h["email"],
                 "[Aglaia / Kairos / Both]": h["brand"], "[Language]": h["language"],
                 "[office/home address]": "(address: trainer to confirm)",
                 "[Day 8 date]": h["day8"], "[Day 9 date]": h["day9"]}.items():
        text = text.replace(k, v)
    return text


def open_tickets(hire: dict, class_key: str) -> list[tuple[str, str, str]]:
    """hire: name, email, start (date), supervisor, brand, language. Returns [(tool, key, url)]."""
    s = _secrets()
    site, auth = s["JIRA_SITE"].strip(), (s["JIRA_EMAIL"].strip(), s["JIRA_TOKEN"].strip())
    import google_sheets as gs
    days = gs.training_days(hire["start"])
    hire = {**hire, "day8": days[7].strftime("%a %d %b"), "day9": days[8].strftime("%a %d %b")}
    def one(x):
        tool, rtype, body = x["tool"], x["type"], _fill(x["text"], hire)
        prefix = "" if x["kind"] == "it" else f"Brand ticket · {x['team']} · "
        r = requests.post(f"https://{site}/rest/api/3/issue", auth=auth, timeout=30, json={"fields": {
            "project": {"key": PROJECT},
            "issuetype": {"name": "Task"},
            "summary": f"{prefix}{rtype} · {hire['name']} (starts {hire['start']:%d %b})",
            "labels": ["new-joiner", class_key, x["team"].lower().replace(" ", "-")],
            "description": {"type": "doc", "version": 1, "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": body}]},
                {"type": "paragraph", "content": [{"type": "text",
                    "text": f"Opened automatically by Nimbo Buddy from /new-hire · class #{class_key}."}]}]},
        }})
        r.raise_for_status()
        key = r.json()["key"]
        log.info("Jira %s opened: %s for %s", key, tool, hire["name"])
        return tool, key, f"https://{site}/browse/{key}"

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as ex:                    # all tickets at once, results in list order
        out = list(ex.map(one, requests_for(hire["brand"])))
    return out
