"""Google login with Calendar (the TV-code login can't ask for Calendar).

Scopes: drive.file (only files the bot created) + calendar.events (create the onboarding invites).
Uses the Desktop client (google_client.json), PKCE, redirect to http://localhost.

  .venv/bin/python google_auth_desktop.py start          -> DMs the trainer the login link in Slack
  (log in → Allow → the browser opens a page that "can't be reached": copy that page's address)
  .venv/bin/python google_auth_desktop.py finish '<that address>'   -> saves google_token.json (locked)
"""

import base64
import hashlib
import json
import secrets
import sys
import urllib.parse
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
CLIENT = json.loads((HERE / "google_client.json").read_text())["installed"]
PENDING = HERE / "data" / "oauth_pending.json"
TOKEN = HERE / "google_token.json"
SCOPES = ["https://www.googleapis.com/auth/drive.file", "https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/gmail.send"]
REDIRECT = "http://localhost"
TRAINER = "U0CGYQKQQHF"


def start() -> None:
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    PENDING.write_text(json.dumps({"verifier": verifier, "state": state}))
    PENDING.chmod(0o600)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": CLIENT["client_id"], "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state})
    env = dict(l.split("=", 1) for l in (HERE / "SECRETS.env").read_text().splitlines() if "=" in l)
    r = requests.post("https://slack.com/api/chat.postMessage", timeout=30,
                      headers={"Authorization": f"Bearer {env['SLACK_BOT_TOKEN'].strip()}"},
                      json={"channel": TRAINER, "text": (
                          f"🔐 <{url}|*Click here to log Nimbo Bot in to Google*> (adds Calendar + sending the welcome email).\n"
                          "Pick your account → if it says *Google hasn't verified this app*: Advanced → Go to Nimbo Bot → "
                          "tick all the boxes → Continue.\nYou'll land on a page that *can't be reached*: that's normal. "
                          "Copy that page's whole address from the browser bar and paste it back here (finish step).")})
    print("Slack:", r.json().get("ok"), r.json().get("error", ""))


def finish(redirected: str) -> None:
    p = json.loads(PENDING.read_text())
    q = urllib.parse.parse_qs(urllib.parse.urlparse(redirected.strip()).query)
    if q.get("state", [""])[0] != p["state"]:
        sys.exit("State doesn't match: start again.")
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": CLIENT["client_id"], "client_secret": CLIENT["client_secret"], "code": q["code"][0],
        "code_verifier": p["verifier"], "grant_type": "authorization_code", "redirect_uri": REDIRECT})
    t = r.json()
    if "access_token" not in t:
        sys.exit(f"Login failed: {t}")
    TOKEN.touch(mode=0o600, exist_ok=True)
    TOKEN.chmod(0o600)
    TOKEN.write_text(json.dumps({"token": t["access_token"], "refresh_token": t.get("refresh_token"),
                                 "token_uri": "https://oauth2.googleapis.com/token", "client_id": CLIENT["client_id"],
                                 "client_secret": CLIENT["client_secret"], "scopes": t["scope"].split()}))
    PENDING.unlink()
    print("LOGIN SAVED. Scopes:", t["scope"])


if __name__ == "__main__":
    start() if sys.argv[1] == "start" else finish(sys.argv[2])
