import json
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image, ImageDraw

from tg_sticker_creator import packs, server, telegram


@pytest.fixture
def data(tmp_path, monkeypatch):
    packs.use_data_dir(tmp_path)
    return tmp_path


def still(path, bg=(255, 255, 255)):
    im = Image.new("RGB", (300, 200), bg)
    ImageDraw.Draw(im).ellipse((90, 40, 210, 160), fill=(200, 40, 40))
    im.save(path)


def clip(path, args="testsrc2=s=320x180:r=25:d=5"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", args, str(path)], check=True)


class FakeTelegram:
    """Keeps one pack in memory and behaves like the Bot API methods the app uses."""

    def __init__(self):
        self.set, self.title, self.n, self.fail_at = None, "", 0, None

    def _new(self, s):
        self.n += 1
        return {"file_id": f"id{self.n}", "emoji": s["emoji_list"], "format": s["format"]}

    def _at(self, fid):
        return next(i for i, s in enumerate(self.set) if s["file_id"] == fid)

    def __call__(self, method, fields=None, files=None, token=None):
        f = fields or {}
        if method == "getMe":
            return {"username": "demo_bot"}
        if method == "getStickerSet":
            if self.set is None:
                raise RuntimeError("Telegram: Bad Request: STICKERSET_INVALID")
            return {"stickers": [dict(s) for s in self.set]}
        if method == "createNewStickerSet":
            self.set, self.title = [self._new(s) for s in f["stickers"]], f["title"]
        elif method == "addStickerToSet":
            if self.fail_at == len(self.set):
                self.fail_at = None
                raise RuntimeError("Telegram: cut off")
            self.set.append(self._new(f["sticker"]))
        elif method == "replaceStickerInSet":
            self.set[self._at(f["old_sticker"])] = self._new(f["sticker"])
        elif method == "deleteStickerFromSet":
            del self.set[self._at(f["sticker"])]
        elif method == "setStickerEmojiList":
            self.set[self._at(f["sticker"])]["emoji"] = f["emoji_list"]
        elif method == "setStickerPositionInSet":
            self.set.insert(f["position"], self.set.pop(self._at(f["sticker"])))
        elif method == "setStickerSetTitle":
            self.title = f["title"]
        else:
            raise AssertionError(method)
        return True


def make_pack(n=4):
    slug = packs.new_pack("My pack")
    for i in range(n):
        still(packs.pack_dir(slug) / "in" / f"{i}.png")
        packs.add(slug, f"{i}.png")
    return slug, [it["id"] for it in packs.load(slug)["items"]]


def test_still_and_background(data):
    slug, ids = make_pack(1)
    it = packs.load(slug)["items"][0]
    assert it["issues"] == [] and (it["w"], it["h"]) == (512, 342)
    it = packs.update(slug, ids[0], {"shape": "1:1", "fit": "cover", "key": {"mode": "auto"}})
    im = Image.open(packs.pack_dir(slug) / "out" / it["out"])
    assert im.size == (512, 512) and im.getpixel((5, 5))[3] == 0 and im.getpixel((256, 256))[3] == 255


@pytest.mark.parametrize("name", ["a.mp4", "a.gif", "a.webp"])
def test_motion_follows_the_rules(data, name):
    slug = packs.new_pack("Motion")
    f = packs.pack_dir(slug) / "in" / name
    if name.endswith(".webp"):
        frames = [Image.new("RGBA", (120, 90), (i * 20, 0, 0, 128)) for i in range(10)]
        frames[0].save(f, save_all=True, append_images=frames[1:], duration=100)
    else:
        clip(f)
    it = packs.add(slug, name)
    assert it["kind"] == "video" and it["issues"] == [] and it["dur"] <= 3
    if name != "a.webp":
        it = packs.update(slug, it["id"], {"start": 1, "end": 2, "key": {"mode": "color"}})
        assert it["issues"] == [] and it["dur"] == pytest.approx(1, abs=0.1)


def test_grainy_video_still_fits(data):
    slug = packs.new_pack("Noise")
    clip(packs.pack_dir(slug) / "in" / "n.mp4", "color=gray:s=480x480:r=30:d=3,noise=alls=80:allf=t")
    assert packs.add(slug, "n.mp4")["issues"] == []


def test_sync(data, monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setattr(packs, "tg", fake)
    monkeypatch.setattr(packs, "_tg", fake)
    slug, ids = make_pack()
    with pytest.raises(ValueError, match="owner"):
        packs.sync(slug)
    telegram.set_owner(1, "Me")

    fake.fail_at = 2   # cut off halfway, then carry on without duplicates
    with pytest.raises(RuntimeError):
        packs.sync(slug)
    packs.sync(slug)
    assert len(fake.set) == 4

    before = {it["id"]: it["file_id"] for it in packs.load(slug)["items"]}
    packs.update(slug, ids[1], {"zoom": 1.5})
    packs.update(slug, ids[2], {"emoji": "🐸"})
    packs.remove(slug, [ids[0]])
    packs.reorder(slug, [ids[3], ids[2], ids[1]])
    packs.set_meta(slug, "Renamed", None)
    packs.sync(slug)
    got = [s["file_id"] for s in fake.set]
    assert got[:2] == [before[ids[3]], before[ids[2]]] and len(got) == 3 and got[2] not in before.values()
    assert fake.set[1]["emoji"] == ["🐸"] and fake.title == "Renamed"
    plan = packs.plan(packs.load(slug))
    assert not any(plan.values())


def test_other_bot_cannot_take_over(data, monkeypatch):
    monkeypatch.setattr(packs, "tg", FakeTelegram())
    slug, _ = make_pack(1)
    telegram.set_owner(1, "Me")
    pack = packs.load(slug)
    pack["remote"] = {"name": "My_pack_by_old_bot"}
    packs.save(slug, pack)
    with pytest.raises(ValueError, match="My_pack_by_old_bot"):
        packs.sync(slug)


def test_token_stays_private(data, monkeypatch):
    monkeypatch.setattr(telegram, "call", lambda *a, **k: {"username": "demo_bot"})
    token = "123456:" + "A" * 30
    telegram.set_token(token)
    assert telegram.CONFIG.stat().st_mode & 0o077 == 0
    packs.new_pack("x")
    assert token not in json.dumps(packs.view(None))


@pytest.fixture
def url(data):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def request(url, body=None, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers)) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_server(url, data):
    (data / "config.json").write_text('{"token": "secret"}')
    slug = json.loads(request(url + "/api/new", b'{"title": "Web"}', Origin=url)[1])["slug"]
    still(data / "x.png")
    ok = request(f"{url}/api/upload?pack={slug}&name=..%2Fx.png", (data / "x.png").read_bytes(), Origin=url)
    assert ok[0] == 200 and len(list((packs.pack_dir(slug) / "in").iterdir())) == 1
    assert request(url + "/")[0] == 200
    assert request(f"{url}/files/{slug}/pack.json", Range="bytes=0-3")[0] == 206
    assert request(url + "/files/..%2Fconfig.json")[0] == 404
    assert request(url + "/api/new", b"{}", Origin="http://evil.example")[0] == 403
    assert request(url + "/api/new", b"{}")[0] == 403
    assert request(url + "/api/state", Host="evil.example")[0] == 403
