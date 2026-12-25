"""Packs on disk, and keeping them in sync with Telegram.

One pack = <data dir>/packs/<slug>/ with in/ (originals), key/ (background removed), prev/ (editor previews),
out/ (finished stickers) and pack.json.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import unicodedata
import uuid
from pathlib import Path

from . import media, telegram
from .render import (CUT_SEC, FITS, KEY_MODES, LONGS, MAX_FPS, MAX_SEC, MAX_STATIC, MAX_VIDEO, SHAPES, SIDE, _key_sig, render)
from .telegram import call as tg
from .telegram import call_patient as _tg

BASE = Path()            # set by use_data_dir()
MAX_ITEMS = 120          # Telegram's limit for a regular pack
DEFAULT_EMOJI = "✨"
LOCK = threading.Lock()  # one pack.json write / ffmpeg run at a time
SYNCING: dict[str, dict] = {}   # pack -> sync progress


def use_data_dir(d: Path) -> None:
    global BASE
    BASE = d / "packs"
    BASE.mkdir(parents=True, exist_ok=True)
    telegram.CONFIG = d / "config.json"


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()).strip("-")
    return s[:40] or f"pack-{int(time.time())}"


def split_emoji(s: str) -> list[str]:
    """Split into single emoji, keeping skin tones, ZWJ sequences, variation selectors and flags together."""
    out: list[str] = []
    join = False
    for ch in s:
        cp = ord(ch)
        if ch.isspace() or ch == ",":
            join = False
            continue
        glue = cp in (0xFE0F, 0xFE0E, 0x20E3) or 0x1F3FB <= cp <= 0x1F3FF or 0xE0020 <= cp <= 0xE007F
        flag2 = 0x1F1E6 <= cp <= 0x1F1FF and out and len(out[-1]) == 1 and 0x1F1E6 <= ord(out[-1]) <= 0x1F1FF
        if out and (join or glue or flag2 or cp == 0x200D):
            out[-1] += ch
        else:
            out.append(ch)
        join = cp == 0x200D
    return [e for e in out if any(unicodedata.category(c) == "So" or ord(c) >= 0x1F000 for c in e)][:20]


def short_name(title: str) -> str:
    """Name used in the pack URL: letters, digits and _, starting with a letter. Telegram adds _by_<bot>."""
    s = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
    if not s or not s[0].isalpha():
        s = ("pack_" + s).strip("_")
    return s[:40].strip("_")


def pack_dir(slug: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug or ""):
        raise ValueError(f"Bad pack name: {slug!r}")
    return BASE / slug


def load(slug: str) -> dict:
    f = pack_dir(slug) / "pack.json"
    if not f.is_file():
        raise ValueError(f"Pack {slug} not found")
    return json.loads(f.read_text(encoding="utf-8"))


def save(slug: str, pack: dict) -> None:
    f = pack_dir(slug) / "pack.json"
    tmp = f.with_name(".pack.json.tmp")
    tmp.write_text(json.dumps(pack, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(f)


def packs() -> list[dict]:
    if not BASE.is_dir():
        return []
    out = []
    for d in sorted(BASE.iterdir()):
        if d.is_dir() and not d.name.startswith('.') and (d / "pack.json").is_file():
            try:
                p = json.loads((d / "pack.json").read_text(encoding="utf-8"))
            except ValueError:
                continue
            items = p.get("items", [])
            out.append({"slug": d.name, "title": p.get("title", d.name), "count": len(items),
                        "live": sum(1 for i in items if not i.get("hold")), "remote": bool(p.get("remote")), "at": p.get("at", 0)})
    return sorted(out, key=lambda p: -p["at"])


def new_pack(title: str) -> str:
    title = (title or "").strip()[:64]
    if not title:
        raise ValueError("Enter a pack title")
    slug, i = slugify(title), 2
    while (BASE / slug).exists():
        slug, i = f"{slugify(title)}-{i}", i + 1
    (BASE / slug / "in").mkdir(parents=True)
    (BASE / slug / "out").mkdir()
    save(slug, {"title": title, "name": short_name(title), "emoji": DEFAULT_EMOJI, "at": time.time(), "items": [], "remote": None})
    return slug


def add(slug: str, src_name: str) -> dict:
    """Append a file from in/ to the pack and render it."""
    d = pack_dir(slug)
    with LOCK:
        pack = load(slug)
        item = {"id": uuid.uuid4().hex[:12], "name": Path(src_name).stem, "src": src_name, "out": "",
                "emoji": pack.get("emoji") or DEFAULT_EMOJI, "shape": "free", "fit": "contain", "long": "cut", "zoom": 1.0, "x": 0, "y": 0,
                "hold": False, "sent": False}
        try:
            render(d, item)
        except Exception:
            (d / "in" / src_name).unlink(missing_ok=True)
            raise
        pack["items"].append(item)
        pack["at"] = time.time()
        save(slug, pack)
    return item


def _find(pack: dict, item_id: str) -> dict:
    for it in pack["items"]:
        if it["id"] == item_id:
            return it
    raise ValueError("That sticker no longer exists")


def update(slug: str, item_id: str, fields: dict) -> dict:
    d = pack_dir(slug)
    with LOCK:
        pack = load(slug)
        it = _find(pack, item_id)
        if "lock" in fields:
            it["lock"] = bool(fields["lock"])
        if it.get("lock"):
            fields = {k: v for k, v in fields.items() if k in ("hold", "emoji", "lock")}
        if "hold" in fields:
            it["hold"] = bool(fields["hold"])
        if "emoji" in fields:
            em = split_emoji(str(fields["emoji"]))
            if not em:
                raise ValueError("Enter at least one emoji (e.g. 🐀)")
            it["emoji"] = "".join(em)
        again = False
        for k, table in (("fit", FITS), ("long", LONGS), ("shape", SHAPES)):
            if fields.get(k) in table and fields[k] != it.get(k, "orig" if k == "shape" else None):
                it[k], again = fields[k], True
        if fields.get("ratio") not in (None, ""):
            v = round(min(4.0, max(0.25, float(fields["ratio"]))), 4)
            if v != it.get("ratio"):
                it["ratio"] = v
                again = again or it.get("shape") == "free"
        for k, lo, hi in (("zoom", 0.05, 10.0), ("x", -1024, 1024), ("y", -1024, 1024)):
            if k in fields:
                v = round(min(hi, max(lo, float(fields[k]))), 3)
                if v != it.get(k, 1.0 if k == "zoom" else 0):
                    it[k], again = v, True
        if it.get("kind") == "video" and ("start" in fields or "end" in fields):
            full = float(it.get("sdur") or 0) or 1e9
            t0 = min(max(0.0, float(fields.get("start", it.get("start") or 0))), full)
            t1 = min(full, max(t0 + 0.05, float(fields.get("end", it.get("end") or full))))
            t0, t1 = round(t0, 3), round(t1, 3)
            if (t0, t1) != (it.get("start") or 0, it.get("end") or full):
                it["start"], it["end"], again = t0, t1, True
        if it.get("kind") == "video" and "rate" in fields:
            v = round(min(4.0, max(0.25, float(fields["rate"]))), 3)
            if v != float(it.get("rate") or 1):
                it["rate"], again = v, True
        if isinstance(fields.get("key"), dict):
            k = fields["key"]
            mode = k.get("mode") if k.get("mode") in KEY_MODES else "off"
            new = {"mode": mode}
            for f, lo, hi in (("tol", 0, 400), ("soft", 1, 400), ("choke", 0, 20)):
                if k.get(f) not in (None, ""):
                    v = min(hi, max(lo, float(k[f])))
                    new[f] = int(v) if f == "choke" else round(v, 1)
            if k.get("keep") and mode != "off":
                new["keep"] = True
            cur = it.get("key") or {"mode": "off"}
            if _key_sig(new) != _key_sig(cur):
                it["key"], again = new, True
        if again:
            render(d, it)
            if it.get("sent"):
                it["stale"] = True
        save(slug, pack)
    return it


def rerender_bad(slug: str) -> int:
    """Render the stickers that break the rules again."""
    d = pack_dir(slug)
    with LOCK:
        pack = load(slug)
        n = 0
        for it in pack["items"]:
            if it.get("issues"):
                render(d, it)
                n += 1
        save(slug, pack)
    return n


def reorder(slug: str, ids: list[str]) -> None:
    """Put the pack in the order of ids. Anything not listed (on hold) follows."""
    with LOCK:
        pack = load(slug)
        by = {it["id"]: it for it in pack["items"]}
        head = [by[i] for i in ids if i in by]
        pack["items"] = head + [it for it in pack["items"] if it["id"] not in set(ids)]
        save(slug, pack)


def remove(slug: str, ids: list[str]) -> None:
    d = pack_dir(slug)
    with LOCK:
        pack = load(slug)
        keep = []
        for it in pack["items"]:
            if it["id"] not in ids:
                keep.append(it)
                continue
            if it.get("sent") and it.get("file_id"):
                pack.setdefault("trash", []).append(it["file_id"])
            if not any(o["src"] == it["src"] for o in pack["items"] if o["id"] not in ids):
                (d / "in" / it["src"]).unlink(missing_ok=True)
            for folder, f in (("out", "out"), ("prev", "prev"), ("key", "keyed")):
                if it.get(f):
                    (d / folder / it[f]).unlink(missing_ok=True)
        pack["items"] = keep
        save(slug, pack)


def set_meta(slug: str, title: str | None, name: str | None, em: str | None = None) -> dict:
    with LOCK:
        pack = load(slug)
        if em is not None:
            e = split_emoji(em)
            if not e:
                raise ValueError("Enter at least one emoji")
            pack["emoji"] = "".join(e)
        if title is not None and title.strip():
            pack["title"] = title.strip()[:64]
        if name is not None:
            if pack.get("remote"):
                raise ValueError("The pack URL cannot change once it is on Telegram")
            n = name.strip()
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", n) or "__" in n or n.endswith("_"):
                raise ValueError("Use letters, digits and _, starting with a letter (40 max, no __ or trailing _)")
            pack["name"] = n
        save(slug, pack)
    return pack


def _input_sticker(i: int, it: dict) -> dict:
    return {"sticker": f"attach://f{i}", "format": "static" if it["kind"] == "static" else "video",
            "emoji_list": split_emoji(it.get("emoji") or DEFAULT_EMOJI) or [DEFAULT_EMOJI]}


def plan(pack: dict) -> dict:
    """What differs from Telegram."""
    live = [it for it in pack["items"] if not it.get("hold")]
    by = {it["id"]: it for it in pack["items"]}
    want = [it["id"] for it in live]
    keep = [i for i in (pack.get("remote_order") or []) if i in by and not by[i].get("hold")]
    return {
        "add": [it["id"] for it in live if not it.get("sent")],
        "replace": [it["id"] for it in live if it.get("sent") and it.get("stale")],
        "emoji": [it["id"] for it in live if it.get("sent") and not it.get("stale") and it.get("emoji") != it.get("sent_emoji")],
        "delete": len(pack.get("trash") or []) + sum(1 for it in pack["items"] if it.get("hold") and it.get("sent")),
        "reorder": keep + [it["id"] for it in live if not it.get("sent")] != want,
        "title": bool(pack.get("remote")) and pack["remote"].get("title") != pack["title"],
    }


def sync_start(slug: str) -> None:
    cur = SYNCING.get(slug)
    if cur and cur.get("running"):
        raise ValueError("Already syncing")
    st = SYNCING[slug] = {"running": True, "done": 0, "total": 0, "step": "Preparing", "at": time.time()}

    def run() -> None:
        try:
            st["result"] = sync(slug, st)
        except Exception as e:
            st["error"] = str(e)
            if "user not found" in str(e).lower() or "PEER_ID_INVALID" in str(e):
                st["error"] += " — the pack owner has not sent /start to this bot yet (press Start in the bot, then pick the owner again in Bot settings)"
        st["running"] = False
    threading.Thread(target=run, daemon=True).start()


def sync(slug: str, st: dict | None = None) -> dict:
    """Make the Telegram pack match the local one: create, add, replace, remove, emoji, order, title. Local files are kept."""
    d = pack_dir(slug)
    who = telegram.settings().get("owner")
    if not who:
        raise ValueError("No pack owner yet (press Start in your bot, then find yourself in Bot settings)")
    with LOCK:
        pack = load(slug)
    live = [it for it in pack["items"] if not it.get("hold")]
    if not live:
        raise ValueError("The pack is empty")
    bad = [it["name"] for it in live if it.get("issues")]
    if bad:
        raise ValueError(f"{len(bad)} sticker(s) break Telegram's rules (marked ×)")
    if len(live) > MAX_ITEMS:
        raise ValueError(f"A pack holds up to {MAX_ITEMS} stickers (now {len(live)})")
    st = st if st is not None else {}
    pl = plan(pack)
    st["total"] = max(1, (len(live) if not pack.get("remote") else len(pl["add"])) + len(pl["replace"]) + pl["delete"] + len(pl["emoji"])
                      + (len(live) if pl["reorder"] else 0))

    def tick(msg: str, k: int = 1) -> None:
        st["done"] = min(st["total"], st.get("done", 0) + k)
        st["step"] = msg

    me = tg("getMe")
    full = f"{pack['name']}_by_{me['username']}"
    url = f"https://t.me/addstickers/{full}"
    made = (pack.get("remote") or {}).get("name")
    if made and made != full:
        raise ValueError(f"This pack was created as {made}. Only the bot that created a pack can change it, so put that bot's token back")
    try:
        tg("getStickerSet", {"name": full})
        exists = True
    except RuntimeError as e:
        if "STICKERSET_INVALID" not in str(e) and "not found" not in str(e).lower():
            raise
        exists = False
    order: list[str] = list(pack.get("remote_order") or []) if exists else []
    if exists and not order:
        got = tg("getStickerSet", {"name": full})["stickers"]
        if got:
            raise ValueError(f"{full} already exists on Telegram ({len(got)} stickers) with no local record. Stopped to avoid duplicates "
                             f"(delete it with /delpack in @Stickers, or change the URL name, then retry)")
    by = {it["id"]: it for it in pack["items"]}
    n = {"add": 0, "replace": 0, "delete": 0, "emoji": 0, "move": 0}

    def file(it: dict) -> Path:
        return d / "out" / it["out"]

    def mark(it: dict) -> None:
        it["sent"], it["sent_emoji"] = True, it.get("emoji")
        it.pop("stale", None)

    def refresh() -> None:
        got = tg("getStickerSet", {"name": full})["stickers"]
        for k, i in enumerate(order):
            if k < len(got) and i in by:
                by[i]["file_id"] = got[k]["file_id"]

    try:
        if not exists:
            for it in pack["items"]:
                it["sent"] = False
                for f in ("stale", "file_id", "sent_emoji"):
                    it.pop(f, None)
            pack["trash"] = []
            # Create with one sticker and add the rest one by one: if a call is cut off, the next sync carries on from there
            first = live[:1]
            tg("createNewStickerSet", {"user_id": who, "name": full, "title": pack["title"], "sticker_type": "regular",
                                       "stickers": [_input_sticker(i, it) for i, it in enumerate(first)]},
               files={f"f{i}": file(it) for i, it in enumerate(first)})
            for it in first:
                mark(it)
                order.append(it["id"])
            n["add"] += len(first)
            tick(f"Pack created ({len(first)})", len(first))
        refresh()
        for it in pack["items"]:
            if it.get("hold") and it.get("sent"):
                if it.get("file_id"):
                    pack.setdefault("trash", []).append(it["file_id"])
                it["sent"] = False
                for f in ("stale", "file_id", "sent_emoji"):
                    it.pop(f, None)
        for fid in list(pack.get("trash") or []):
            try:
                tg("deleteStickerFromSet", {"sticker": fid})
            except RuntimeError:
                pass
            pack["trash"].remove(fid)
            n["delete"] += 1
            tick("Removed")
        order[:] = [i for i in order if i in by and not by[i].get("hold")]
        if n["delete"]:
            refresh()
        for it in live:
            if it.get("sent") and it.get("stale") and it.get("file_id"):
                tg("replaceStickerInSet", {"user_id": who, "name": full, "old_sticker": it["file_id"], "sticker": _input_sticker(0, it)},
                   files={"f0": file(it)})
                mark(it)
                n["replace"] += 1
                tick("Replaced")
        for it in live:
            if not it.get("sent"):
                _tg("addStickerToSet", {"user_id": who, "name": full, "sticker": _input_sticker(0, it)}, files={"f0": file(it)})
                mark(it)
                order.append(it["id"])
                n["add"] += 1
                tick("Added")
        refresh()
        for it in live:
            if it.get("emoji") != it.get("sent_emoji") and it.get("file_id"):
                tg("setStickerEmojiList", {"sticker": it["file_id"], "emoji_list": split_emoji(it["emoji"]) or [DEFAULT_EMOJI]})
                it["sent_emoji"] = it["emoji"]
                n["emoji"] += 1
                tick("Emoji updated")
        for pos, it in enumerate(live):
            i = it["id"]
            if pl["reorder"]:
                tick("Reordered")
            if pos < len(order) and order[pos] != i and i in order and it.get("file_id"):
                tg("setStickerPositionInSet", {"sticker": it["file_id"], "position": pos})
                order.remove(i)
                order.insert(pos, i)
                n["move"] += 1
                refresh()
        if exists and (pack.get("remote") or {}).get("title") != pack["title"]:
            tg("setStickerSetTitle", {"name": full, "title": pack["title"]})
    finally:
        with LOCK:
            cur = load(slug)
            cur_by = {it["id"]: it for it in cur["items"]}
            for i, it in by.items():
                if i in cur_by:
                    for k in ("sent", "sent_emoji", "file_id", "stale"):
                        if k in it:
                            cur_by[i][k] = it[k]
                        else:
                            cur_by[i].pop(k, None)
            cur["trash"] = pack.get("trash") or []
            cur["remote_order"] = order
            if order:
                cur["remote"] = {"name": full, "url": url, "at": time.time(), "title": cur["title"]}
            save(slug, cur)
    return {"name": full, "url": url, **n}


def export(slug: str, all_video: bool = True) -> Path:
    """Numbered files in export/ plus list.txt, for sending to @Stickers by hand.
    @Stickers takes one format per pack, so with all_video stills become one-second WEBMs."""
    d = pack_dir(slug)
    with LOCK:
        pack = load(slug)
    live = [it for it in pack["items"] if not it.get("hold")]
    if not live:
        raise ValueError("The pack is empty")
    ex = d / "export"
    ex.mkdir(exist_ok=True)
    for old in ex.iterdir():
        if old.is_file() and (old.suffix in (".webm", ".png", ".webp") or old.name == "list.txt" or old.name.startswith("._")):
            old.unlink(missing_ok=True)
    lines = [pack["title"], "", "@Stickers → " + ("/newvideo" if all_video else "/newpack (one per format)") + " → send in this order, as files → then the emoji.", ""]
    for i, it in enumerate(live, 1):
        src = d / "out" / it["out"]
        name = re.sub(r"[^\w.-]+", "_", it.get("name") or "sticker")
        if it["kind"] == "static" and all_video:
            dst = ex / f"{i:02d}_{name}.webm"
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "30", "-i", str(src), "-t", "1",
                                "-vf", "format=yuva420p", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", "-b:v", "0", "-crf", "24",
                                "-an", "-f", "webm", str(dst)], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError((r.stderr.strip().splitlines() or ["ffmpeg failed"])[-1])
        else:
            dst = ex / f"{i:02d}_{name}{src.suffix}"
            dst.write_bytes(src.read_bytes())
        lines.append(f"{i:2d}. {dst.name}  {it.get('emoji') or DEFAULT_EMOJI}")
    (ex / "list.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ex


def view(slug: str | None) -> dict:
    ps = packs()
    slug = slug if slug and any(p["slug"] == slug for p in ps) else (ps[0]["slug"] if ps else "")
    pack = load(slug) if slug else None
    sy = SYNCING.get(slug)
    return {"packs": ps, "slug": slug, "pack": pack, "plan": plan(pack) if pack else None, "telegram": telegram.status(),
            "syncing": dict(sy) if sy else None,
            "limits": {"side": SIDE, "sec": MAX_SEC, "fps": MAX_FPS, "video": MAX_VIDEO, "static": MAX_STATIC, "items": MAX_ITEMS},
            "shapes": SHAPES, "keys": KEY_MODES, "fits": FITS, "longs": LONGS, "cut": CUT_SEC, "accept": sorted(media.ACCEPT)}
