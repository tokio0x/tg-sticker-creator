"""Turn a source file into a sticker: longest side 512, PNG/WEBP for stills, VP9 WEBM (3s, 30fps, 256 KB) for motion.

https://core.telegram.org/stickers
"""
from __future__ import annotations

import math
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import keying, media

SIDE, MAX_SEC, MAX_FPS = 512, 3.0, 30
MAX_VIDEO, MAX_STATIC = 256 * 1024, 512 * 1024
CUT_SEC = 2.95               # cutting at exactly 3.0 can give a container of 3.03s, which Telegram rejects
KEY_W, KEY_SEC = 768, 30     # working copy with the background removed: at most this wide and this long
FITS = {"contain": "Fit", "cover": "Fill"}
LONGS = {"cut": "First 3s", "speed": "Speed up"}
SHAPES = {"free": "Free", "orig": "Original", "1:1": "1:1", "4:3": "4:3", "3:4": "3:4", "16:9": "16:9", "9:16": "9:16"}
RATIOS = {"1:1": 1.0, "4:3": 4 / 3, "3:4": 3 / 4, "16:9": 16 / 9, "9:16": 9 / 16}
KEY_MODES = {"off": "Off", "auto": "Auto", "white": "White", "black": "Black", "color": "Edge color"}


def canvas(sw: int, sh: int, shape: str, ratio: float | None = None) -> tuple[int, int]:
    """Output frame (w, h). The longest side is always 512, the other one is even, at most 4:1. Same maths as skCanvas in app.js."""
    r = (ratio if shape == "free" and ratio else None) or RATIOS.get(shape) or (sw / sh if sw and sh else 1.0)
    r = min(4.0, max(0.25, r))
    even = lambda v: max(2, int(v / 2 + 0.5) * 2)   # noqa: E731
    return (SIDE, min(SIDE, even(SIDE / r))) if r >= 1 else (min(SIDE, even(SIDE * r)), SIDE)


def place(sw: int, sh: int, cw: int, ch: int, tf: tuple) -> tuple[int, int, int, int]:
    """Source size + (fit, zoom, offset) -> (width, height, left, top) inside the frame. Same maths as skPlace in app.js."""
    fit, zoom, dx, dy = tf
    base = (max if fit == "cover" else min)(cw / sw, ch / sh)
    nw, nh = max(1, round(sw * base * zoom)), max(1, round(sh * base * zoom))
    return nw, nh, round((cw - nw) / 2 + dx), round((ch - nh) / 2 + dy)


def _key_opts(src: Path, k: dict):
    m, key0, measured = keying.resolve(src, k["mode"])
    o = keying.Opts.for_mode(m, k.get("tol"), k.get("soft"), k.get("choke"), measured=measured)
    return m, key0, o


def _key_sig(k: dict) -> str:
    return f"{k.get('mode')}:{k.get('tol')}:{k.get('soft')}:{k.get('choke')}:{int(bool(k.get('keep')))}"


def _key_one(rgb: np.ndarray, m: str, key0: np.ndarray, o, keep: bool) -> np.ndarray:
    """Key one frame. keep: only remove background connected to the border, so similar colors inside the subject stay."""
    out = keying.key_frame(rgb, m, key0, o)
    if keep and m not in ("shadow", "light"):
        inside = ~keying._outside(out[..., 3] / 255.0)
        out[inside, :3] = rgb[inside]
        out[inside, 3] = 255
    return out


def _key_static(src: Path, dst: Path, k: dict) -> dict:
    with Image.open(src) as im:
        im.seek(0)
        rgba = np.asarray(ImageOps.exif_transpose(im).convert("RGBA"))
    m, key0, o = _key_opts(src, k)
    out = _key_one(np.ascontiguousarray(rgba[..., :3]), m, key0, o, bool(k.get("keep")))
    out[..., 3] = (out[..., 3].astype(np.uint16) * rgba[..., 3] // 255).astype(np.uint8)
    Image.fromarray(out, "RGBA").save(dst, compress_level=3)
    return {"mode": m, "tol": o.tol, "soft": o.soft, "choke": o.choke}


def _key_video(src: Path, dst: Path, k: dict) -> dict:
    """Key every frame into a transparent ProRes 4444 file. GIF and animated WebP go through here too."""
    p = media.probe(src)
    if not p.codec:
        raise ValueError(f"{src.name} has no video")
    w, h = p.width, p.height
    if w > KEY_W:
        w, h = KEY_W, h * KEY_W / w
    w, h = max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)
    fps = min(MAX_FPS, round(p.fps) or MAX_FPS) if p.fps else MAX_FPS
    m, key0, o = _key_opts(src, k)
    with media.ffmpeg_input(src, p) as inp:
        dec = subprocess.Popen(["ffmpeg", "-v", "error", *inp, "-t", str(KEY_SEC), "-vf", f"fps={fps},scale={w}:{h}:flags=bicubic",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                                "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", str(dst)],
                               stdin=subprocess.PIPE)
        size, n = w * h * 3, 0
        try:
            while True:
                buf = dec.stdout.read(size)
                if len(buf) < size:
                    break
                rgb = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                enc.stdin.write(_key_one(rgb, m, keying.frame_key(rgb, m, key0), o, bool(k.get("keep"))).tobytes())
                n += 1
        finally:
            enc.stdin.close()
            enc.wait()
            dec.stdout.close()
            dec.wait()
    if enc.returncode != 0 or n == 0:
        dst.unlink(missing_ok=True)
        raise RuntimeError("Could not remove the background (ffmpeg)")
    return {"mode": m, "tol": o.tol, "soft": o.soft, "choke": o.choke}


def _apply_key(d: Path, item: dict) -> None:
    """Create or drop the keyed copy to match item['key']. Unchanged settings are not keyed again."""
    k = item.get("key") or {}
    on = k.get("mode", "off") != "off"
    old = d / "key" / item["keyed"] if item.get("keyed") else None
    if not on:
        if old:
            old.unlink(missing_ok=True)
            _drop_prev(d, item)
        for f in ("keyed", "keyed_sig", "key_info"):
            item.pop(f, None)
        item.pop("key", None)
        return
    sig = _key_sig(k)
    if item.get("keyed_sig") == sig and old and old.is_file():
        return
    (d / "key").mkdir(exist_ok=True)
    src = d / "in" / item["src"]
    dst = d / "key" / f"{item['id']}{'.png' if item['kind'] == 'static' else '.mov'}"
    item["key_info"] = (_key_static if item["kind"] == "static" else _key_video)(src, dst, k)
    item["keyed"], item["keyed_sig"] = dst.name, sig
    _drop_prev(d, item)


def _drop_prev(d: Path, item: dict) -> None:
    if item.get("prev"):
        (d / "prev" / item["prev"]).unlink(missing_ok=True)
        item.pop("prev", None)


def _source(d: Path, item: dict) -> Path:
    """What to render from: the keyed copy if there is one, else the original."""
    if item.get("keyed") and (d / "key" / item["keyed"]).is_file():
        return d / "key" / item["keyed"]
    return d / "in" / item["src"]


def render(d: Path, item: dict) -> None:
    """in/ -> (remove background) -> out/. Writes size, length and rule check results into item."""
    item["kind"] = media.kind_of(d / "in" / item["src"])
    _apply_key(d, item)
    src = _source(d, item)
    (d / "out").mkdir(exist_ok=True)
    old = d / "out" / item["out"] if item.get("out") else None
    stem = f"{Path(item['src']).stem}-{item['id'][:4]}"
    shape = item.get("shape") if item.get("shape") in SHAPES else "orig"
    tf = (item.get("fit", "contain"), float(item.get("zoom", 1)), float(item.get("x", 0)), float(item.get("y", 0)))
    ratio = float(item["ratio"]) if item.get("ratio") else None
    if item["kind"] == "static":
        out, item["sw"], item["sh"] = _render_static(src, d / "out" / stem, shape, tf, ratio)
    else:
        p0 = media.probe(d / "in" / item["src"])
        item["sw"], item["sh"] = p0.width, p0.height
        out = d / "out" / f"{stem}.webm"
        trim = (item.get("start"), item.get("end"))
        item["sdur"], item["sfps"] = _render_video(src, out, (p0.width or SIDE, p0.height or SIDE), shape, tf,
                                                   item.get("long", "cut"), trim, float(item.get("rate") or 1), ratio)
        if not item.get("prev") or not (d / "prev" / item["prev"]).is_file():
            item["prev"] = _proxy(src, d / "prev" / f"{item['id']}.webm")
    if old and old != out:
        old.unlink(missing_ok=True)
    item["out"] = out.name
    item["at"] = time.time()
    item.update(check(out, item["kind"]))


def _render_static(src: Path, out: Path, shape: str, tf: tuple, ratio: float | None = None) -> tuple[Path, int, int]:
    """out has no suffix. PNG, or WEBP when the PNG is over 512 KB."""
    with Image.open(src) as im:
        im.seek(0)
        im = ImageOps.exif_transpose(im).convert("RGBA")
    sw, sh = im.size
    cw, ch = canvas(sw, sh, shape, ratio)
    nw, nh, x, y = place(sw, sh, cw, ch, tf)
    cv = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    fg = im.resize((nw, nh), Image.LANCZOS)
    # Crop to the frame first: alpha_composite takes no negative offsets, and paste() with a mask squares the edge alpha
    l, t, r, b = max(0, -x), max(0, -y), min(nw, cw - x), min(nh, ch - y)
    if r > l and b > t:
        cv.alpha_composite(fg.crop((l, t, r, b)), (x + l, y + t))
    png, webp = out.with_suffix(".png"), out.with_suffix(".webp")
    cv.save(png, optimize=True)
    if png.stat().st_size <= MAX_STATIC:
        webp.unlink(missing_ok=True)
        return png, sw, sh
    png.unlink()
    for q in (96, 92, 88, 82, 75, 65):
        cv.save(webp, quality=q, method=6)
        if webp.stat().st_size <= MAX_STATIC:
            break
    return webp, sw, sh


def _render_video(src: Path, out: Path, dims: tuple[int, int], shape: str, tf: tuple, long: str,
                  trim: tuple = (None, None), rate: float = 1.0, ratio: float | None = None) -> tuple[float, float]:
    """trim = (start, end) in seconds of the source, rate = playback speed, dims = size of the original source.
    dims decides the frame, because the keyed copy may be scaled down."""
    p = media.probe(src)
    if not p.codec:
        raise ValueError(f"{src.name} has no video")
    full = p.duration or MAX_SEC
    t0 = min(max(0.0, float(trim[0] or 0)), max(0.0, full - 0.05))
    t1 = min(full, float(trim[1])) if trim[1] else full
    if t1 - t0 < 0.05:
        t1 = min(full, t0 + 0.05)
    dur = (t1 - t0) / rate
    if long == "speed" and dur > CUT_SEC:
        rate, dur = (t1 - t0) / CUT_SEC, CUT_SEC
    fps0 = min(MAX_FPS, round(p.fps) or MAX_FPS) if p.fps else MAX_FPS
    cw, ch = canvas(*dims, shape, ratio)
    nw, nh, x, y = place(*dims, cw, ch, tf)

    def chain(fps: int) -> str:
        vf = ["format=rgba"]
        if t0 > 0 or t1 < full:
            vf.append(f"trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS")
        if abs(rate - 1) > 1e-3:
            vf.append(f"setpts=PTS/{rate:.5f}")
        vf.append(f"fps={fps}")
        vf.append(f"scale={nw}:{nh}:flags=lanczos,format=rgba[fg];color=c=black@0:s={cw}x{ch}:r={fps},format=rgba[bg];"
                  f"[bg][fg]overlay=x={x}:y={y}:shortest=1,format=yuva420p")
        return "[0:v]" + ",".join(vf)

    tmp = out.with_name(f".part-{out.name}")

    def enc(crf: int, fps: int, kbps: int = 0) -> int:
        q = ["-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k"] if kbps else ["-b:v", "0", "-crf", str(crf)]
        with media.ffmpeg_input(src, p) as inp:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inp, "-filter_complex", chain(fps),
                                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-deadline", "good", "-cpu-used", "2", "-row-mt", "1",
                                "-auto-alt-ref", "0", *q, "-an", "-t", f"{min(CUT_SEC, dur):.3f}", "-f", "webm", str(tmp)],
                               capture_output=True, text=True)
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError((r.stderr.strip().splitlines() or ["ffmpeg failed"])[-1])
        return tmp.stat().st_size

    # Start with good quality. Over 256 KB: raise crf by how far over it is (crf +6 is roughly half the size),
    # then halve the frame rate.
    crf, fps = 24, fps0
    for _ in range(8):
        size = enc(crf, fps)
        if size <= MAX_VIDEO:
            break
        if crf >= 60:
            if fps < fps0:
                break
            fps, crf = max(8, fps0 // 2), 40
            continue
        crf = min(60, crf + max(4, math.ceil(6 * math.log2(size / MAX_VIDEO * 1.1))))
    # Last resort for grainy footage: ask for a bitrate instead of a quality. VP9 with alpha encodes color and alpha
    # separately and ends up about twice as large as asked, so start a bit under half.
    if size > MAX_VIDEO:
        kbps = MAX_VIDEO * 8 / max(0.2, min(CUT_SEC, dur)) / 1000 * 0.45
        for _ in range(5):
            size = enc(0, fps, max(20, int(kbps)))
            if size <= MAX_VIDEO:
                break
            kbps *= MAX_VIDEO / size * 0.9
    tmp.replace(out)
    return round(full, 3), round(p.fps, 3)


def check(out: Path, kind: str) -> dict:
    """Does the result follow Telegram's rules? No issues means OK."""
    issues: list[str] = []
    size = out.stat().st_size
    if kind == "static":
        with Image.open(out) as im:
            w, h = im.size
        info = {"w": w, "h": h, "dur": 0, "fps": 0, "bytes": size}
        if size > MAX_STATIC:
            issues.append(f"{size // 1024} KB ({MAX_STATIC // 1024} KB max)")
    else:
        p = media.probe(out)
        info = {"w": p.width, "h": p.height, "dur": round(p.duration, 2), "fps": round(p.fps, 2), "bytes": size}
        if p.codec != "vp9":
            issues.append(f"Not VP9 ({p.codec})")
        if p.duration > MAX_SEC:
            issues.append(f"{p.duration:.2f}s (3s max)")
        if p.fps > MAX_FPS + 0.01:
            issues.append(f"{p.fps:.0f}fps (30 max)")
        if size > MAX_VIDEO:
            issues.append(f"{size // 1024} KB ({MAX_VIDEO // 1024} KB max)")
        if p.audio:
            issues.append("Has audio")
    if max(info["w"], info["h"]) != SIDE:
        issues.append(f"{info['w']}×{info['h']} (longest side must be 512)")
    return {**info, "issues": issues}


def _proxy(src: Path, dst: Path) -> str:
    """Small VP9 copy of the source for the editor, so GIF and animated WebP can be scrubbed in a <video>."""
    p = media.probe(src)
    dst.parent.mkdir(exist_ok=True)
    fps = min(MAX_FPS, round(p.fps) or MAX_FPS) if p.fps else MAX_FPS
    with media.ffmpeg_input(src, p) as inp:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inp,
                            "-vf", f"format=rgba,fps={fps},scale='min(480,iw)':-2:flags=bicubic,format=yuva420p",
                            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-deadline", "realtime", "-cpu-used", "8", "-row-mt", "1",
                            "-b:v", "0", "-crf", "34", "-an", *(["-t", f"{p.duration:.4f}"] if p.frames else []), "-f", "webm", str(dst)],
                           capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr.strip().splitlines() or ["ffmpeg failed"])[-1])
    return dst.name
