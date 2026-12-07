"""Deploy the static site (index.html + privacy.html) to the Cloudflare Worker "nimbo".

Static files only: no server code, nothing connected to the bot.
Key: ../CLOUDFLARE.env (locked, Workers Scripts:Edit only, IP-limited to the deploy machine).
Run:  ../bot/.venv/bin/python deploy.py
"""
import base64, hashlib, json
from pathlib import Path
import requests

HERE = Path(__file__).resolve().parent
FILES = {"/index.html": "text/html", "/privacy.html": "text/html",
         "/media/nimbo-new-hire-demo.mp4": "video/mp4", "/media/nimbo-new-hire-poster.jpg": "image/jpeg",
         "/media/nimbo-buddy-demo.mp4": "video/mp4", "/media/nimbo-buddy-poster.jpg": "image/jpeg"}
SCRIPT = "nimbo"

env = dict(l.split("=", 1) for l in (HERE.parent / "CLOUDFLARE.env").read_text().split() if "=" in l)
API = f"https://api.cloudflare.com/client/v4/accounts/{env['CLOUDFLARE_ACCOUNT_ID']}"
AUTH = {"Authorization": f"Bearer {env['CLOUDFLARE_API_TOKEN']}"}


def ok(r):
    d = r.json()
    if not d.get("success"):
        raise SystemExit(f"Cloudflare said no: {d.get('errors')}")
    return d["result"]


data = {p: (HERE / p.lstrip("/")).read_bytes() for p in FILES}
hashes = {p: hashlib.sha256(b).hexdigest()[:32] for p, b in data.items()}
manifest = {p: {"hash": hashes[p], "size": len(b)} for p, b in data.items()}

s = ok(requests.post(f"{API}/workers/scripts/{SCRIPT}/assets-upload-session",
                     headers=AUTH, json={"manifest": manifest}, timeout=30))
token = s["jwt"]
by_hash = {h: p for p, h in hashes.items()}
for bucket in s.get("buckets") or []:
    files = {h: (h, base64.b64encode(data[by_hash[h]]).decode(), FILES[by_hash[h]]) for h in bucket}
    r = ok(requests.post(f"{API}/workers/assets/upload?base64=true",
                         headers={"Authorization": f"Bearer {token}"}, files=files, timeout=60))
    if r and r.get("jwt"):
        token = r["jwt"]

meta = {"compatibility_date": "2026-11-12", "assets": {"jwt": token}}
ok(requests.put(f"{API}/workers/scripts/{SCRIPT}", headers=AUTH, timeout=60,
                files={"metadata": (None, json.dumps(meta), "application/json")}))
print("Deployed:", ", ".join(FILES))
