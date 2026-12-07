"""Match check: does every fact on a Nimbo deck agree with the official Guidelines?

For each bullet / table row / step of a deck spec (content/decks/*.json):
  1. its sources must exist (P7.2 = process P7 step 2 · OV:<topic> = Overview row ·
     GL:<issue> = Guidelines row · TP:<template> = Templates row)
  2. every number in it must appear in its sources (no invented 7s, 10%s or €s)
  3. Claude reads the fact next to its sources and answers MATCH / MISMATCH / UNSUPPORTED
Facts with no source are listed for a human glance (agenda lines, activity instructions…).

Run:  .venv/bin/python deck_check.py ../content/decks/09-refunds.json
Writes a report next to the deck: 09-refunds.check.md. Exit code 1 if anything fails.
"""

import csv
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic

HERE = Path(__file__).resolve().parent
GL = HERE.parent / "content" / "guidelines"
MODEL = "claude-haiku-5-5"
VOTES = 2                          # each fact is judged twice; any non-MATCH wins


def load_sources() -> dict[str, str]:
    src = {}
    for r in csv.DictReader(open(GL / "03-processes.csv", newline="")):
        code = r["Process"].split(" ·")[0].strip()
        src[f"{code}.{r['Step']}"] = f"{r['Process']}, step {r['Step']}: {r['What to do']}"
    head = []
    for r in csv.reader(open(GL / "01-overview.csv", newline="")):
        if not r or not r[0].strip():
            continue
        if r[0].strip() in ("Topic", "#") or (r[0].isupper() and not any(x.strip() for x in r[1:])):
            head = [x.strip() for x in r]          # a section's header row, e.g. Topic | AGLAIA | KAIROS
            continue
        cells = [(head[i] if i < len(head) and head[i] not in ("Details", "Rule", "") else "", x.strip())
                 for i, x in enumerate(r[1:], 1) if x.strip()]
        src[f"OV:{r[0].strip()}"] = r[0].strip() + " · " + " · ".join(f"{h}: {x}" if h else x for h, x in cells)
    for r in csv.DictReader(open(GL / "02-guidelines.csv", newline="")):
        src[f"GL:{r['Issue']}"] = (f"{r['Issue']} ({r['Customer says']}) · AGLAIA: {r['AGLAIA']} · "
                                   f"KAIROS website: {r['KAIROS (website)']} · KAIROS marketplaces: "
                                   f"{r['KAIROS (Amazon / TikTok)']}")
    TG = GL.parent / "trainers-guide"
    for i, r in enumerate(csv.DictReader(open(TG / "03-checklist.csv", newline="")), 1):
        src[f"CL:{i}"] = f"Trainer's Guide checklist ({r['When']}): {r['Task']}"
    head = []
    for r in csv.reader(open(TG / "02-new-hire-setup.csv", newline="")):
        if not r or not r[0].strip():
            continue
        if r[0].isupper() and not any(x.strip() for x in r[1:]):
            continue
        if r[0] in ("Schedule", "Tool", "#"):
            head = r
            continue
        src[f"NH:{r[0].strip()}"] = "New hire setup · " + " · ".join(
            f"{h}: {x}" for h, x in zip(head, r) if x.strip() and h.strip())
    for r in csv.DictReader(open(TG / "05-daily-tips.csv", newline="")):
        src[f"DT:{r['Day']}"] = f"Daily tip {r['Day']} ({r['Topic of the day']}): {r[list(r)[2]]}"
    for r in csv.DictReader(open(GL / "04-templates.csv", newline="")):
        src[f"TP:{r['Template']}"] = f"Template '{r['Template']}' (when: {r['When to use']}): {r['Text (copy this)']}"
    return src


def facts(spec: dict):
    """(slide no., label, claim, context, sources)"""
    for i, s in enumerate(spec["slides"], 1):
        for b in s.get("bullets", []):
            yield i, s.get("title", ""), b["text"], "", b.get("src", [])
        for st in s.get("steps", []):
            yield i, s["title"], f"{st['head']}: {st['text']}", "", st.get("src", [])
        for r in s.get("rows", []):
            if s["left_head"] in ("AGLAIA",):                 # brand comparison: both sides are claims
                yield i, s["title"], f"AGLAIA: {r['left']} · KAIROS: {r['right']}", "", r.get("src", [])
            else:                                             # scenario on the left, claim on the right
                ctx = f"{s['left_head']}: {r['left']} (the slide's column for this text is titled '{s['right_head']}')"
                yield i, s["title"], r["right"], ctx, r.get("src", [])


NUM = re.compile(r"\d+(?:[.,]\d+)?")


def numbers_ok(claim: str, sources: str) -> list[str]:
    have = set(NUM.findall(sources))
    return [n for n in NUM.findall(claim) if n not in have]


PROMPT = """You check a slide of a customer care training deck against the company's official guidelines.

GUIDELINES (the only truth):
{sources}

SLIDE TEXT TO CHECK:
{claim}
{context}
Answer with JSON only: {{"verdict": "MATCH" | "MISMATCH" | "UNSUPPORTED", "why": "<one short sentence>"}}
- MATCH: everything the slide text states is said by, or follows directly from, the guidelines above.
- MISMATCH: the slide text contradicts the guidelines (a different number, rule, brand, team or step).
- UNSUPPORTED: the slide text adds a rule or fact that the guidelines above don't contain.
Simplified wording is fine. Leaving details out is fine. Judge only what the slide text states.
Strict on names: a case status, template, team, tool, channel or process step named on the slide must be
the one the guidelines name for that situation (e.g. 'On hold' vs 'Pending' are different statuses)."""


def llm_check(client, claim, context, src_text):
    ctx = f"(Context, not to check: {context})\n" if context else ""
    r = client.messages.create(model=MODEL, max_tokens=1500, messages=[{
        "role": "user", "content": PROMPT.format(sources=src_text, claim=claim, context=ctx)}])
    text = "".join(b.text for b in r.content if b.type == "text")
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0))
    except Exception:
        return {"verdict": "ERROR", "why": text[:200]}


def main(path: str) -> int:
    spec_path = Path(path)
    spec = json.loads(spec_path.read_text())
    src = load_sources()
    env = dict(l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)
    client = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"].strip())

    rows, unsourced, jobs = [], [], []
    for slide, title, claim, context, ids in facts(spec):
        if not ids:
            unsourced.append((slide, claim))
            continue
        missing = [x for x in ids if x not in src]
        src_text = "\n".join(f"[{x}] {src[x]}" for x in ids if x in src)
        jobs.append((slide, title, claim, context, ids, missing, src_text))

    def run(job):
        slide, title, claim, context, ids, missing, src_text = job
        if missing:
            return slide, claim, ids, "MISSING SOURCE", f"unknown source id(s): {', '.join(missing)}"
        bad_nums = numbers_ok(claim, src_text)
        # the judge is not deterministic: ask twice and keep the stricter verdict
        votes = [llm_check(client, claim, context, src_text) for _ in range(VOTES)]
        res = next((v for v in votes if v.get("verdict") != "MATCH"), votes[0])
        verdict, why = res.get("verdict", "ERROR"), res.get("why", "")
        if bad_nums:
            verdict, why = "NUMBER NOT IN SOURCE", f"{', '.join(bad_nums)} not found in the sources. " + why
        return slide, claim, ids, verdict, why

    with ThreadPoolExecutor(5) as ex:
        rows = list(ex.map(run, jobs))

    ok = sum(r[3] == "MATCH" for r in rows)
    lines = [f"# Match check: {spec_path.name}", "",
             f"**{ok}/{len(rows)} sourced facts match the Guidelines.** "
             f"{len(unsourced)} lines have no source (instructions, agenda): listed at the bottom.", "",
             "| Slide | Fact | Sources | Verdict | Why |", "|---|---|---|---|---|"]
    for slide, claim, ids, verdict, why in sorted(rows):
        mark = "✅" if verdict == "MATCH" else "❌"
        lines.append(f"| {slide} | {claim.replace('|', '/')} | {', '.join(ids)} | {mark} {verdict} | {why.replace('|', '/')} |")
    lines += ["", "## Lines without a source (check by eye: no policy facts allowed here)", ""]
    lines += [f"- slide {s}: {c}" for s, c in unsourced]
    report = spec_path.with_suffix(".check.md")
    report.write_text("\n".join(lines) + "\n")
    print(f"{ok}/{len(rows)} match · {len(unsourced)} unsourced · report: {report}")
    for r in rows:
        if r[3] != "MATCH":
            print(f"  ❌ slide {r[0]}: {r[3]}: {r[1][:90]} → {r[4]}")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
