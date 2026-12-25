"""Remove a flat background: per-pixel distance from the background color, with the color spill taken back out of the edges."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}
RIM = 3   # the outermost pixels of a compressed video are often off-color, so they are left out of measurements


def _edge(a: np.ndarray) -> np.ndarray:
    """Pixels along the border (2% wide, without the outer RIM)."""
    h, w = a.shape[:2]
    b, r = max(RIM + 2, min(h, w) // 50), RIM
    a = a[r:h - r, r:w - r]
    return np.concatenate([a[:b].reshape(-1, 3), a[-b:].reshape(-1, 3), a[:, :b].reshape(-1, 3), a[:, -b:].reshape(-1, 3)])


def border_color(a: np.ndarray) -> np.ndarray:
    """Median border color. Still the background if the subject touches the border a little."""
    return np.median(_edge(a), axis=0)


def frame_key(rgb: np.ndarray, mode: str, key0: np.ndarray) -> np.ndarray:
    """Background color of this frame. It can drift from frame to frame, so measure it again unless the subject covers the border."""
    if mode in ("shadow", "light"):
        return key0
    c = border_color(rgb)
    return c if np.sqrt(((c - key0) ** 2).sum()) < 100 else key0


def measure_tol(frames: list[np.ndarray], mode: str, key: np.ndarray) -> float:
    """Automatic threshold: the unevenness of the background along the border, plus a margin."""
    worst = 0.0
    for rgb in frames:
        a = rgb.astype(np.float32)
        if mode == "shadow":
            v = 255 - a.min(axis=2)
        elif mode == "light":
            v = a.max(axis=2)
        else:
            v = np.sqrt(((a - frame_key(rgb, mode, key)) ** 2).sum(axis=2))
        far = Image.fromarray(((v >= 150) * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(17))
        h, w = v.shape
        b, r = max(RIM + 2, min(h, w) // 50), RIM
        edge = np.zeros((h, w), bool)
        edge[:b], edge[-b:], edge[:, :b], edge[:, -b:] = True, True, True, True
        edge[:r], edge[-r:], edge[:, :r], edge[:, -r:] = False, False, False, False
        vals = v[edge & (np.asarray(far) == 0)]
        if vals.size:
            worst = max(worst, float(np.percentile(vals, 99.5)))
    if mode in ("shadow", "light"):
        return float(np.clip(worst * 1.08 + 4, 4, 80))
    return float(np.clip(worst + 12, 25, 140))


def detect(a: np.ndarray) -> tuple[str, np.ndarray]:
    """Pick a mode from the border color -> (mode, background color)."""
    c = border_color(a)
    if c.min() > 200:
        return "white", np.array([255.0, 255.0, 255.0])
    if c.max() < 50:
        return "black", np.array([0.0, 0.0, 0.0])
    return "color", c


def _edge_band(alpha: np.ndarray, px: int = 3) -> np.ndarray:
    """Semi-transparent pixels plus px inwards, where color spill remains."""
    m = Image.fromarray(((alpha < 0.98) * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(px * 2 + 1))
    return np.asarray(m) > 0


def _reach(mask: np.ndarray) -> np.ndarray:
    """Flood fill from the top-left corner, done run by run in numpy (much faster than ImageDraw.floodfill)."""
    h, w = mask.shape

    def run_ids(m: np.ndarray) -> np.ndarray:
        brk = ~m
        brk[:, 0] = True
        return np.cumsum(brk.ravel()).reshape(m.shape)

    rows, cols = run_ids(mask), run_ids(mask.T)
    top = int(max(rows.max(), cols.max())) + 1
    reach = np.zeros((h, w), bool)
    reach[0, 0] = bool(mask[0, 0])
    n = int(reach[0, 0])
    while n:
        hit = np.zeros(top, bool)
        hit[rows[reach]] = True
        reach = hit[rows] & mask
        hit = np.zeros(top, bool)
        hit[cols[reach.T]] = True
        reach = (hit[cols] & mask.T).T
        k = int(np.count_nonzero(reach))
        if k == n:
            break
        n = k
    return reach


def _outside(alpha: np.ndarray, px: int = 2, thin: int = 0, keep: int = 3) -> np.ndarray:
    """Background connected to the border. Same-colored parts inside the subject (eye whites, pupils) are not included.
    thin > 0: ignore lines up to thin*2 px wide that touch the background, then keep the outer `keep` px of them."""
    h, w = alpha.shape
    m = np.full((h + 2, w + 2), 255, np.uint8)
    m[1:-1, 1:-1] = (alpha < 0.5) * 255
    img = Image.fromarray(m)
    if thin:
        img = img.filter(ImageFilter.MinFilter(thin * 2 + 1))
    o = Image.fromarray((_reach(np.asarray(img) == 255) * 255).astype(np.uint8))
    grow = max(thin - keep, 0) + px if thin else px
    if grow:
        o = o.filter(ImageFilter.MaxFilter(grow * 2 + 1))
    return np.asarray(o)[1:-1, 1:-1] > 0


@dataclass
class Opts:
    """tol = color distance that becomes fully transparent, soft = width of the soft edge, choke = pixels to shrink the shape by."""
    tol: float = 45
    soft: float = 75
    choke: int = 0

    @classmethod
    def for_mode(cls, mode: str, tol=None, soft=None, choke=None, measured: float | None = None) -> "Opts":
        d = cls(tol=8) if mode in ("shadow", "light") else cls()
        t = float(tol) if tol is not None else measured if measured is not None else d.tol
        return cls(round(t, 1), d.soft if soft is None else max(1.0, float(soft)), d.choke if choke is None else int(choke))


def key_frame(rgb: np.ndarray, mode: str, key: np.ndarray, opts: Opts | None = None) -> np.ndarray:
    """RGB (h, w, 3) uint8 -> RGBA (h, w, 4) uint8."""
    o = opts or Opts.for_mode(mode)
    a = rgb.astype(np.float32)
    if mode in ("shadow", "light"):
        raw = (255 - a.min(axis=2)) if mode == "shadow" else a.max(axis=2)
        alpha = np.clip((raw * 1.08 - o.tol) / max(255 - o.tol, 1), 0, 1)
    else:
        d = np.sqrt(((a - key) ** 2).sum(axis=2))
        alpha = np.clip((d - o.tol) / o.soft, 0, 1)
        if key.max() - key.min() < 60:
            alpha = np.where(_outside(alpha, thin=6 if key.mean() < 128 else 0), alpha, 1.0)
    r = RIM
    alpha[:r], alpha[-r:] = alpha[r:r + 1], alpha[-r - 1:-r]
    alpha[:, :r], alpha[:, -r:] = alpha[:, r:r + 1], alpha[:, -r - 1:-r]
    if o.choke > 0:
        alpha = np.asarray(Image.fromarray((alpha * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(o.choke * 2 + 1))) / 255.0
    if mode == "shadow":
        col = (a - (1 - alpha[..., None]) * 255) / np.maximum(alpha[..., None], 1e-3)
    elif mode == "light":
        col = a / np.maximum(alpha[..., None], 1e-3)
    else:
        col = (a - (1 - alpha[..., None]) * key) / np.maximum(alpha[..., None], 1e-3)
        strong, weak = key > 128, key <= 128
        if strong.any() and weak.any():
            band = _edge_band(alpha)
            spill = np.clip(col[..., strong].min(axis=2) - col[..., weak].max(axis=2), 0, None)
            fix = col.copy()
            fix[..., strong] -= spill[..., None]
            col = np.where(band[..., None], fix, col)
    out = np.dstack([np.clip(col, 0, 255), alpha * 255])
    out[alpha == 0, :3] = 0
    return out.round().astype(np.uint8)


def _choose(rgb: np.ndarray, mode: str) -> tuple[str, np.ndarray]:
    return detect(rgb) if mode == "auto" else (mode, np.array(NAMED.get(mode, border_color(rgb)), dtype=np.float32))


def _probe(src: Path) -> tuple[int, int, str, float]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                        "-of", "json", str(src)], capture_output=True, text=True, check=True)
    j = json.loads(r.stdout)
    s = j["streams"][0]
    return int(s["width"]), int(s["height"]), s["r_frame_rate"], float(j.get("format", {}).get("duration") or 0)


def frame_at(src: Path, at: float = 0.0) -> np.ndarray:
    """The image itself, or the video frame at position `at` (0 to 1)."""
    if src.suffix.lower() in IMG_EXT:
        return np.asarray(Image.open(src).convert("RGB"))
    w, h, _, dur = _probe(src)
    t = max(0.0, min(dur - 0.05, dur * max(0.0, min(1.0, at)))) if dur else 0.0
    def grab(at_sec: float) -> bytes:
        return subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at_sec:.3f}", "-i", str(src), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                              capture_output=True, check=True).stdout

    r_out = grab(t)
    if len(r_out) < w * h * 3 and t > 0:
        r_out = grab(0.0)
    if len(r_out) < w * h * 3:
        raise RuntimeError("Could not read a frame")
    return np.frombuffer(r_out[: w * h * 3], np.uint8).reshape(h, w, 3)


_MEASURED: dict = {}   # (file, mtime, mode) -> result, so moving a slider does not measure again


def resolve(src: Path, mode: str) -> tuple[str, np.ndarray, float]:
    """(mode, background color, automatic threshold). Videos are measured at the start, middle and end."""
    ck = (str(src), src.stat().st_mtime, mode)
    if ck not in _MEASURED:
        frames = [frame_at(src, 0.0)] if src.suffix.lower() in IMG_EXT else [frame_at(src, t) for t in (0.0, 0.5, 0.95)]
        m, key = _choose(frames[0], mode)
        _MEASURED[ck] = (m, key, measure_tol(frames, m, key))
    return _MEASURED[ck]
