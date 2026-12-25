"""Telegram Bot API, and the settings file that holds your bot token.

Every user brings their own bot. A bot can only create packs on behalf of someone who pressed Start in it, and only
the bot that created a pack can change it later.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CONFIG = Path()   # set by packs.use_data_dir()


def settings() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(s: dict) -> None:
    """Readable by you only: the token gives full control of the bot."""
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_name(".config.json.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    tmp.replace(CONFIG)


def call(method: str, fields: dict | None = None, files: dict[str, Path] | None = None, token: str | None = None):
    """One Bot API call. Errors carry Telegram's own description, never the token."""
    token = token or settings().get("token")
    if not token:
        raise ValueError("No bot token yet (Bot settings)")
    fields = {k: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in (fields or {}).items()}
    if files:
        bd = uuid.uuid4().hex
        body = b""
        for k, v in fields.items():
            body += f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, p in files.items():
            ctype = {".webm": "video/webm", ".webp": "image/webp"}.get(p.suffix, "image/png")
            body += f'--{bd}\r\nContent-Disposition: form-data; name="{k}"; filename="{k}{p.suffix}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
            body += p.read_bytes() + b"\r\n"
        body += f"--{bd}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={bd}"}
    else:
        body, headers = json.dumps(fields).encode(), {"Content-Type": "application/json"}
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            j = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
        except ValueError:
            raise RuntimeError(f"Telegram: HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Could not reach Telegram ({e.reason})") from None
    except TimeoutError:
        raise RuntimeError("Telegram did not answer in time") from None
    if not j.get("ok"):
        raise RuntimeError(f"Telegram: {j.get('description', 'failed')}")
    return j["result"]


def call_patient(method: str, fields: dict | None = None, files: dict | None = None):
    """call(), but wait and retry when Telegram asks to slow down (up to 60 s)."""
    for _ in range(3):
        try:
            return call(method, fields, files)
        except RuntimeError as e:
            m = re.search(r"retry after (\d+)", str(e))
            if not m or int(m.group(1)) > 60:
                raise
            time.sleep(int(m.group(1)) + 1)
    return call(method, fields, files)


def status() -> dict:
    """What the page may know. The token itself never goes back to the browser."""
    s = settings()
    return {"token": bool(s.get("token")), "bot": s.get("bot", ""), "owner": s.get("owner"), "ownerName": s.get("ownerName", "")}


def set_token(token: str) -> str:
    """Check the token with Telegram, then store it. Another bot means the owner has to press Start again."""
    token = token.strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("That does not look like a bot token (123456789:ABC…)")
    me = call("getMe", token=token)
    s = settings()
    if s.get("bot") != me["username"]:
        s.pop("owner", None)
        s.pop("ownerName", None)
    _save(s | {"token": token, "bot": me["username"]})
    return me["username"]


def find_owner() -> list[dict]:
    """People who recently pressed Start in the bot, so nobody has to look up a numeric ID."""
    seen: dict[int, dict] = {}
    for u in call("getUpdates", {"allowed_updates": ["message"]}):
        frm = (u.get("message") or {}).get("from")
        if frm and not frm.get("is_bot"):
            seen[frm["id"]] = {"id": frm["id"], "name": " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x),
                               "username": frm.get("username", "")}
    return list(seen.values())


def set_owner(uid: int, name: str) -> None:
    _save(settings() | {"owner": int(uid), "ownerName": name[:64]})
