"""One-command health check: every connection + the security basics. Prints ✅/❌ per check.

Run:  .venv/bin/python healthcheck.py
Read-only: it creates nothing (except fetching tokens).
"""

import json
import os
import subprocess
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
env = dict(l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)
env = {k: v.strip() for k, v in env.items()}
results = []


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {str(e)[:120]}"
    results.append(ok)
    print(f"{'✅' if ok else '❌'} {name}" + (f"  ({detail})" if detail else ""))


def slack():
    r = requests.post("https://slack.com/api/auth.test", headers={"Authorization": f"Bearer {env['SLACK_BOT_TOKEN']}"},
                      timeout=20).json()
    return r.get("ok"), r.get("team", r.get("error"))


def bot_service():
    s = subprocess.run(["systemctl", "is-active", "nimbo-buddy"], capture_output=True, text=True).stdout.strip()
    e = subprocess.run(["systemctl", "is-enabled", "nimbo-buddy"], capture_output=True, text=True).stdout.strip()
    return s == "active" and e == "enabled", f"{s}, {e} on boot"


def google():
    import google_sheets as gs
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    tok = json.loads(gs.TOKEN.read_text())
    _, drive = gs._services()
    n = len(drive.files().list(fields="files(id)", pageSize=100).execute()["files"])
    cal = build("calendar", "v3", credentials=Credentials.from_authorized_user_info(tok), cache_discovery=False)
    cal.events().list(calendarId="primary", maxResults=1).execute()
    scopes = sorted(s.rsplit("/", 1)[-1] for s in tok["scopes"])
    return scopes == ["calendar.events", "drive.file", "gmail.send"], f"Drive sees {n} bot files only · scopes {scopes}"


def claude():
    import anthropic
    r = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"]).models.retrieve("claude-haiku-5-5")
    return bool(r.id), r.id


def jira():
    r = requests.get(f"https://{env['JIRA_SITE']}/rest/api/3/myself", auth=(env["JIRA_EMAIL"], env["JIRA_TOKEN"]), timeout=20)
    return r.status_code == 200, env["JIRA_SITE"]


def zoom():
    r = requests.post("https://zoom.us/oauth/token", timeout=20,
                      params={"grant_type": "account_credentials", "account_id": env["ZOOM_ACCOUNT_ID"]},
                      auth=(env["ZOOM_CLIENT_ID"], env["ZOOM_CLIENT_SECRET"]))
    return r.status_code == 200 and "meeting:write" in r.json().get("scope", ""), "create-meetings scope"


def site():
    a = requests.get("https://nimbo.kallisteris.com/", timeout=20).status_code
    b = requests.get("https://nimbo.kallisteris.com/privacy", timeout=20).status_code
    return (a, b) == (200, 200), f"home {a} · privacy {b}"


def secret_files():
    files = ["SECRETS.env", "google_token.json", "google_client.json", "../CLOUDFLARE.env"]
    files += [str(p.relative_to(HERE)) for p in HERE.glob("client_secret_*.json")]
    bad = [f for f in files if (HERE / f).exists() and oct((HERE / f).stat().st_mode)[-3:] != "600"]
    return not bad, "all 600" if not bad else f"not locked: {bad}"


def git_safe():
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
    leaked = [f for f in tracked.splitlines() if any(x in f for x in ("SECRETS", "token", "client_secret", "CLOUDFLARE", "data/"))]
    diff = subprocess.run(["git", "log", "-p", "--all"], cwd=ROOT, capture_output=True, text=True).stdout
    keys = [k for k in ("SLACK_BOT_TOKEN", "ANTHROPIC_API_KEY", "JIRA_TOKEN", "ZOOM_CLIENT_SECRET") if env.get(k) and env[k] in diff]
    status = subprocess.run(["git", "status", "-sb"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()[0]
    return not leaked and not keys, f"no secret files or keys in any commit · {status}"


def open_ports():
    out = subprocess.run(["ss", "-tlnH"], capture_output=True, text=True).stdout
    public = [l.split()[3] for l in out.splitlines() if l.split()[3].startswith(("0.0.0.0", "*:", "[::]"))
              and not l.split()[3].endswith((":22",))]
    return not public, "bot listens on nothing (Socket Mode)" if not public else f"public listeners: {public}"


def sanitising():
    import new_hire
    return new_hire.sheet_safe("=HYPERLINK(1)").startswith("'") and "<" not in new_hire.slack_safe("<@here>"), \
        "formula + Slack-mention injection blocked"


def trainers_only():
    import new_hire
    return len(new_hire.TRAINERS) >= 1, f"/new-hire allowlist: {len(new_hire.TRAINERS)} trainer(s)"


os.chdir(HERE)
for name, fn in [("Slack bot", slack), ("Bot service (systemd)", bot_service), ("Google Drive + Calendar", google),
                 ("Claude API", claude), ("Jira", jira), ("Zoom", zoom), ("Public page", site),
                 ("Secret files locked", secret_files), ("Git: no secrets", git_safe), ("No open ports", open_ports),
                 ("Input sanitising", sanitising), ("Trainer-only /new-hire", trainers_only)]:
    check(name, fn)
print(f"\n{sum(results)}/{len(results)} checks passed")
