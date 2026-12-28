# ReelSense

**Friends send you more reels than you can watch? ReelSense watches them for you and tells you which are worth your time.**

It sits at the edge of your Windows screen, finds the reels in the chat you have open, and lets AI watch the ones you
pick. Each gets a short summary, a score from 1 to 10 and a verdict: Watch, Maybe or Skip.

![Picking reels, reading their summaries, and the AI keys page](docs/screenshot.png)

> **Beta.** ReelSense is new and has been tested on few PCs. Please report problems under Issues.

## What it does
- **Finds reels by itself** in Discord, WhatsApp, Telegram, Instagram and Messenger. No copying and pasting.
- **Shows who sent each reel and when**, newest first. Reels you sent yourself are left out; you can change this in Settings.
- **Watches the picture and listens to the sound**, and reads the caption too.
- **Learns your taste** from topics you pick and from your thumbs up and down.
- **Adds a Summarize button** to reels on Instagram, Facebook, YouTube Shorts, TikTok and Threads, and next to reel links in chat apps.
- **Writes summaries in your language.**

Supported links: Instagram, Facebook, TikTok, YouTube, X, Pinterest, Bluesky, Streamable and public Threads posts.
Photo and text posts are left out.

## Install
You need 64-bit Windows 11.

1. Download `ReelSense-Setup.exe` from the [Releases](https://github.com/Mahinul-Kabir/ReelSense/releases/latest) page and open it.
2. The file is not signed, so Windows may say "Windows protected your PC". If you trust it, choose **More info**, then **Run anyway**.
3. Rest your mouse on the right edge of the screen and click the small tab to open ReelSense.

ReelSense downloads new versions by itself and shows an **Update** button when one is ready. Windows then asks for
permission once. You can turn this off in Settings. To uninstall, use Windows Settings > Apps.

## Get a free AI key
ReelSense needs a key for an AI service. Google's is free and needs no card.

1. Open [Google AI Studio](https://aistudio.google.com/apikey) and sign in.
2. Choose **Create API key** and copy it.
3. In ReelSense, open **Settings > Manage AI keys > Add a key**, paste it, and choose **Test and add**.

The free plan has a daily limit that Google can change. You can add keys from other platforms as well: ReelSense uses
them from top to bottom and moves on when one runs out. It only uses models that can both see and hear.

## Add the browser extension
You need this for the Instagram and Messenger websites, and for the Summarize button on reels. It also works for
websites that Chrome or Edge installed as an app.

1. Open `chrome://extensions` (or `edge://extensions`).
2. Turn on **Developer mode**, and leave it on.
3. Choose **Load unpacked** and select `C:\Program Files\ReelSense\app\extension`.
4. Open Instagram or Messenger. **Settings** in ReelSense then says "Extension connected".

## Privacy
The full text is in [PRIVACY.md](PRIVACY.md).

- ReelSense has no account, no server of its own, and no tracking.
- It reads the chat window in front of you only to find video links, with who sent them and when. It does not save or send your messages.
- It also notices video links you copy. You can turn this off in Settings.
- **Reels you summarize are sent to the AI service whose key you added**, with their caption, the interests you entered
  and short descriptions of reels you rated. For YouTube, Google gets the link instead of the video. Free plans,
  including Google's, may use this content to improve their products, so do not summarize private videos you would not
  share with them.
- To show titles and pictures, it looks up the links it finds on the site they come from.
- It also contacts GitHub for new versions of ReelSense, PyPI for updates of the downloader, and models.dev for the list
  of AI models.
- Everything else stays on your PC:

| Place | What |
|---|---|
| `%LOCALAPPDATA%\ReelSense` | Settings, summaries, pictures and problem log. AI keys are encrypted for your Windows account |
| `%TEMP%\ReelSense` | Videos, only until their summary is ready |
| `Videos\ReelSense` | Videos you chose to keep |

## Good to know
- AI makes mistakes. A summary or score can be wrong.
- Private reels usually cannot be summarized.
- Sender names and dates work best when the chat app is in English.
- Sites change often. If reels stop downloading, choose **Settings > Update downloader**.
- Some sites do not allow downloading videos. Follow their terms and the rights of the people who made them.
- ReelSense is not connected to or approved by Meta, Google, TikTok, Discord, Telegram or any other company named here.

## Build it yourself
You need Windows and 64-bit [Python](https://www.python.org/downloads/) 3.15.

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe app.pyw
```

The last line starts ReelSense. To make `dist\ReelSense-Setup.exe`:

```
.venv\Scripts\python.exe installer\build.py
```

| File | What it does |
|---|---|
| `app.pyw` | Start here: tray icon, chats, background work |
| `card.py`, `widgets.py` | The side card, the edge tab and their look |
| `ai.py`, `platforms.json` | AI platforms, their limits, and the order of keys and models |
| `hearing_test.mp4` | Short clip used to test that a model really sees and hears |
| `core.py` | Links, settings, downloads |
| `chat_reader.py` | Reads reel links from the open chat window, and where they are on the screen |
| `floating.py` | The button next to reel links in chat apps, and its summary bubble |
| `bridge.py`, `extension/` | The browser extension and its connection to the app |
| `store/` | Builds the extension package for the Chrome Web Store, and the text of its page |
| `installer/` | Builds `ReelSense.exe`, the setup and the uninstaller |

To publish a new version, change `VERSION` in `core.py` and push a tag with the same number, such as `v3.4`. GitHub then
builds the setup file and publishes it, and installed copies pick it up.

## License
[MIT](LICENSE). The setup file also contains Python, Qt (PySide6), yt-dlp and comtypes, each under its own license; see
`LICENSES.txt` in the installed folder.
