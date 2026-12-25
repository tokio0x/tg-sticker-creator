# TG Sticker Creator

Make Telegram sticker packs from images, GIFs and videos, and update them with one click.

![The editor: the pack on the left, the selected sticker on the right](docs/screenshot.png)

It runs on your own computer and opens in your browser. Drop files in, arrange them five in a row like Telegram does, and press **Sync**.

- **Any source**: PNG, JPG, WebP, GIF, animated WebP, MP4, MOV, WebM, MKV
- **Fits Telegram's rules for you**: 512 px, 3 seconds, 30 fps, file size limits. Stills and animations can share a pack
- **Crop freely** by dragging the frame, or pick 1:1, 4:3, 16:9 and so on
- **Trim and change speed** on a small timeline
- **Remove flat backgrounds** (white, black or any single color), in videos too
- **Update later**: add, replace, reorder, delete or change emoji, and Sync sends only what changed

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [ffmpeg](https://ffmpeg.org/download.html). On a Mac with [Homebrew](https://brew.sh):

```bash
brew install uv ffmpeg
```

Then:

```bash
uvx --from git+https://github.com/tokio0x/tg-sticker-creator tg-sticker-creator
```

Your browser opens http://127.0.0.1:8766. Press Ctrl+C in the terminal to stop.

Developed and tested on macOS. Linux and Windows should work, but have not been tested.

## Connect your bot (once)

Telegram only lets bots manage packs from outside the app, so you use a bot of your own. It takes about a minute, and the bot does not need to be running anywhere.

1. In Telegram, send `/newbot` to [@BotFather](https://t.me/BotFather) and follow the steps. **Choose the username with care**: it becomes part of every pack link, as in `t.me/addstickers/MyPack_by_yourbot`.
2. In the app, press **Set up bot**, paste the token from BotFather and save it.
3. Open your bot in Telegram and press **Start**. Back in the app, press **Find me** and pick yourself.

Now press **Create pack**. After that the same button says **Sync**, with a list of what will change.

Good to know:

- Only the bot that created a pack can change it. Keep the bot, or you will have to edit the pack by hand in @Stickers.
- The pack belongs to your Telegram account, so it also shows up in [@Stickers](https://t.me/Stickers).
- Don't want a bot, or `_by_yourbot` in the link? Use **Export files** and send them to @Stickers yourself.

## Shortcuts

| Key | |
|---|---|
| Arrow keys, Shift + arrows | Move the image 1 px, 10 px |
| `+` `-`, or Ctrl / ⌘ + wheel | Zoom |
| Shift while dragging a corner | Keep the frame's shape |
| Space, `,` `.` | Play / pause, step one frame |
| `I` `O` | Start / end of the clip |
| `H` | Hold: leave a sticker out of the pack without deleting it |
| `L` | Lock a finished sticker |

## Your files and your token

Everything is stored in `~/.tg-sticker-creator` (change it with `--data`): your packs, the original files, and `config.json` with the bot token.

- The server only answers your own computer. Nothing is sent anywhere except to Telegram, when you connect the bot or sync.
- **Anyone with the bot token controls the bot.** Do not share `config.json`. If it leaks, send `/revoke` to @BotFather and save the new token in the app.

## Development

```bash
git clone https://github.com/tokio0x/tg-sticker-creator
cd tg-sticker-creator
uv run tg-sticker-creator
uv run pytest
```

Python standard library server, plain JavaScript, no build step.

## License

[MIT](LICENSE). Not affiliated with Telegram.
