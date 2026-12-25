"""Measure source files and feed them to ffmpeg."""
from __future__ import annotations

import json
import statistics
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

STILL_EXT = {".png", ".jpg", ".jpeg"}
MAYBE_ANIMATED = {".gif", ".webp"}   # more than one frame -> video, one frame -> still
VIDEO_EXT = {".webm", ".mp4", ".mov", ".m4v", ".mkv"}
ACCEPT = STILL_EXT | MAYBE_ANIMATED | VIDEO_EXT
ANIM_EXT = {".webp"}                 # ffmpeg cannot decode animated WebP, so Pillow splits it into frames


@dataclass
class Probe:
    width: int = 0
    height: int = 0
    duration: float = 0.0
    fps: float = 0.0
    codec: str = ""
    alpha: bool = False
    audio: bool = False
    frames: list[float] = field(default_factory=list)   # frame durations (s) when Pillow has to split the file


_PROBES: dict[tuple[str, float], Probe] = {}


def probe(src: Path) -> Probe:
    """Size, duration, transparency and audio of a file. Cached by path and mtime."""
    k = (str(src), src.stat().st_mtime)
    if k in _PROBES:
        return _PROBES[k]
    if src.suffix.lower() in ANIM_EXT:
        _PROBES[k] = _probe_anim(src)
        return _PROBES[k]
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,width,height,r_frame_rate:stream_tags=alpha_mode:format=duration",
                        "-of", "json", str(src)], capture_output=True, text=True)
    p = Probe()
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        d = {}
    for s in d.get("streams", []):
        if s.get("codec_type") == "video" and not p.codec:
            p.codec = s.get("codec_name", "")
            p.width, p.height = int(s.get("width") or 0), int(s.get("height") or 0)
            num, _, den = (s.get("r_frame_rate") or "0/1").partition("/")
            p.fps = float(num) / float(den or 1) if float(den or 1) else 0.0
            p.alpha = (s.get("tags") or {}).get("alpha_mode") == "1" or p.codec == "gif"
        elif s.get("codec_type") == "audio":
            p.audio = True
    try:
        p.duration = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        pass
    _PROBES[k] = p
    return p


def _probe_anim(src: Path) -> Probe:
    """Animated WebP, measured with Pillow."""
    p = Probe()
    try:
        with Image.open(src) as im:
            n = getattr(im, "n_frames", 1)
            for i in range(n):
                im.seek(i)
                im.load()
                p.frames.append((im.info.get("duration") or 100) / 1000)
                if not p.alpha and im.mode in ("RGBA", "LA", "PA"):
                    p.alpha = im.getchannel("A").getextrema()[0] < 255
            p.width, p.height = im.size
    except OSError:
        return p
    p.codec = "webp" if n > 1 else "webp-still"
    p.duration = sum(p.frames)
    p.fps = 1 / statistics.median(p.frames) if p.frames else 0.0
    return p


@contextmanager
def ffmpeg_input(src: Path, p: Probe) -> Iterator[list[str]]:
    """ffmpeg input arguments. Animated WebP is written out as PNG frames and passed as an ffconcat list that keeps each frame's duration."""
    if not p.frames:
        yield [*_decoder(p), "-i", str(src)]
        return
    with tempfile.TemporaryDirectory(prefix="tg-sticker-") as d, Image.open(src) as im:
        lines = ["ffconcat version 1.0"]
        for i, dur in enumerate(p.frames):
            im.seek(i)
            f = f"f{i:05d}.png"
            im.convert("RGBA").save(Path(d) / f, compress_level=1)
            # Images are read at 25fps by default, which rounds times to 0.04s; 1000 keeps the original timing
            lines += [f"file {f}", "option framerate 1000", f"duration {dur:.4f}"]
        lines += [f"file {f}", "option framerate 1000"]
        (Path(d) / "list.ffconcat").write_text("\n".join(lines) + "\n", encoding="utf-8")
        yield ["-f", "concat", "-safe", "0", "-i", str(Path(d) / "list.ffconcat")]


def _decoder(p: Probe) -> list[str]:
    """Transparent WebM only keeps its alpha when decoded with libvpx (the default decoder drops it)."""
    if p.alpha and p.codec == "vp9":
        return ["-c:v", "libvpx-vp9"]
    if p.alpha and p.codec == "vp8":
        return ["-c:v", "libvpx"]
    return []


def kind_of(src: Path) -> str:
    """Returns static or video."""
    ext = src.suffix.lower()
    if ext in STILL_EXT:
        return "static"
    if ext in VIDEO_EXT:
        return "video"
    try:
        with Image.open(src) as im:
            return "video" if getattr(im, "n_frames", 1) > 1 else "static"
    except OSError as e:
        raise ValueError(f"{src.name} is not readable") from e


def unique(stem: str, ext: str, out_dir: Path) -> Path:
    """A path in out_dir that is not taken yet."""
    p = out_dir / f"{stem}{ext}"
    i = 2
    while p.exists():
        p = out_dir / f"{stem}-{i}{ext}"
        i += 1
    return p
