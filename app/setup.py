"""Einrichtungsseite: Google-Dienstkonto-Schlüssel und Bing-API-Key sicher auf den Server bringen.

Erreichbar unter https://<host>/setup/<MCP_TOKEN>. Die Schlüssel landen im Volume /keys
(nur für die Container dieses Projekts), nie in Umgebungsvariablen oder im Code.
Die Seite zeigt gespeicherte Schlüssel nie an, nur ob sie vorhanden sind.
"""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

KEYS_DIR = Path(os.getenv("KEYS_DIR", "/keys"))
GOOGLE_FILE = KEYS_DIR / "google-service-account.json"
BING_FILE = KEYS_DIR / "bing_api_key"
MAX_BODY = 64 * 1024


def _write_secret(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.touch(mode=0o600, exist_ok=True)
    tmp.write_text(text)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def google_status() -> str:
    if not GOOGLE_FILE.exists():
        return "fehlt"
    try:
        data = json.loads(GOOGLE_FILE.read_text())
        return f"gespeichert – Dienstkonto {data.get('client_email', '?')}"
    except Exception:  # noqa: BLE001
        return "gespeichert, aber nicht lesbar"


def bing_status() -> str:
    return "gespeichert" if BING_FILE.exists() and BING_FILE.read_text().strip() else "fehlt"


def save(form: dict[str, str]) -> list[str]:
    messages = []
    google = (form.get("google") or "").strip()
    if google:
        try:
            data = json.loads(google)
        except json.JSONDecodeError:
            messages.append("Google: Das ist kein gültiges JSON. Bitte den ganzen Inhalt der Schlüsseldatei einfügen.")
        else:
            missing = [k for k in ("type", "client_email", "private_key") if k not in data]
            if data.get("type") != "service_account" or missing:
                messages.append("Google: Das ist kein Dienstkonto-Schlüssel (type service_account, client_email, private_key).")
            else:
                _write_secret(GOOGLE_FILE, json.dumps(data))
                messages.append(f"Google: gespeichert für {data['client_email']}.")
    bing = (form.get("bing") or "").strip()
    if bing:
        if len(bing) < 16 or any(c.isspace() for c in bing):
            messages.append("Bing: Der Key sieht nicht richtig aus.")
        else:
            _write_secret(BING_FILE, bing)
            messages.append("Bing: gespeichert.")
    if not messages:
        messages.append("Nichts eingetragen.")
    messages.append("Der Sammler startet den Abruf innerhalb von ca. einer Minute.")
    return messages


PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Datendienst einrichten</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;color:#222;line-height:1.5}}
textarea,input{{width:100%;box-sizing:border-box;font:13px ui-monospace,monospace;padding:.5rem;border:1px solid #bbb;border-radius:6px}}
textarea{{height:11rem}} label{{font-weight:600;display:block;margin-top:1.2rem}}
button{{margin-top:1.2rem;padding:.6rem 1.2rem;border:0;border-radius:6px;background:#1f5fbf;color:#fff;font-size:1rem;cursor:pointer}}
.status{{background:#f3f5f8;border-radius:6px;padding:.6rem 1rem}} .msg{{background:#e9f6ec;border-radius:6px;padding:.6rem 1rem}}
small{{color:#666}}
</style></head><body>
<h1>Datendienst einrichten</h1>
<div class="status"><b>Google:</b> {google}<br><b>Bing:</b> {bing}</div>
{messages}
<form method="post" autocomplete="off">
<label for="google">Google-Dienstkonto-Schlüssel (JSON)</label>
<input type="file" id="file" accept=".json,application/json">
<small>Datei auswählen oder den Inhalt unten einfügen. Leer lassen, um den gespeicherten Schlüssel zu behalten.</small>
<textarea id="google" name="google" spellcheck="false" placeholder='{{"type": "service_account", ...}}'></textarea>
<label for="bing">Bing-Webmaster-API-Key</label>
<input type="password" id="bing" name="bing" spellcheck="false" placeholder="Leer lassen, um den gespeicherten Key zu behalten">
<button type="submit">Speichern</button>
</form>
<script>
document.getElementById('file').addEventListener('change', function (e) {{
  var f = e.target.files[0]; if (!f) return;
  var r = new FileReader(); r.onload = function () {{ document.getElementById('google').value = r.result; }}; r.readAsText(f);
}});
</script>
</body></html>"""


def render(messages: list[str] | None = None) -> bytes:
    msg = ""
    if messages:
        msg = '<p class="msg">' + "<br>".join(html.escape(m) for m in messages) + "</p>"
    return PAGE.format(google=html.escape(google_status()), bing=html.escape(bing_status()),
                       messages=msg).encode()


async def handle(scope, receive, send) -> None:
    method = scope.get("method", "GET")
    messages = None
    if method == "POST":
        body = b""
        while True:
            event = await receive()
            body += event.get("body", b"")
            if len(body) > MAX_BODY:
                return await _respond(send, 413, b"zu gross", "text/plain")
            if not event.get("more_body"):
                break
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
        messages = save(form)
    elif method != "GET":
        return await _respond(send, 405, b"", "text/plain")
    await _respond(send, 200, render(messages), "text/html; charset=utf-8")


async def _respond(send, status: int, body: bytes, ctype: str) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", ctype.encode()), (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"), (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer")]})
    await send({"type": "http.response.body", "body": body})
