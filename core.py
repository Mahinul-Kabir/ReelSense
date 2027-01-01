"""ReelSense core: link detection, settings and downloading (no UI)."""
import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import importlib
import importlib.machinery
import io
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from collections import namedtuple
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

NAME = "ReelSense"  # of the folders and registry entries, and to notice a copy that is already running
VERSION = "3.7"
REPO = "Mahinul-Kabir/ReelSense"  # where new versions are published
BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / NAME
VIDEOS = Path(tempfile.gettempdir()) / NAME  # downloads waiting to be summarized
MAX_MB = 200


def _videos_folder():
    """The user's Videos folder, which may have been moved to another drive."""
    place, guid = ctypes.c_wchar_p(), uuid.UUID("{18989B1D-99B5-455B-841C-AB7C74E4DDFC}").bytes_le
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(place)) == 0:
            return Path(place.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(place)
    return Path.home() / "Videos"


KEPT = _videos_folder() / "ReelSense"


def adopt_old_data():
    """Before 3.0, settings and summaries were kept in the program's own folder. Bring them along once."""
    old = BASE / "data"
    if (DATA / "settings.json").exists() or not (old / "settings.json").exists():
        return
    shutil.copytree(old, DATA, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("temp", "log.txt*", "settings.json"))
    shutil.copy2(old / "settings.json", DATA)  # last, as it marks that everything has arrived


def start_command():
    """Program and arguments that start ReelSense: its own .exe, or Python when that is missing."""
    for exe in (BASE.parent / "ReelSense.exe", BASE / "ReelSense.exe"):  # installed, or run from its source
        if exe.exists():
            return [str(exe)]
    return [str(BASE / ".venv" / "Scripts" / "pythonw.exe"), str(BASE / "app.pyw")]


# ---------- link detection ----------
# A video link found in a chat: who sent it, when (seconds since 1970, 0 = unknown) and whether the day is certain.
Shared = namedtuple("Shared", "url sender sent day_known", defaults=("", 0, True))

_PATTERNS = [  # (site, path of a video there)
    (r"(?:[\w-]+\.)?facebook\.com", r"/(?:reel/\d+|share/[rvp]/[\w-]+|share/[\w-]{5,}|[^/]+/videos/(?:[^/]+/)?\d+"
                                    r"|groups/[^/]+/(?:posts|permalink)/\d+|[^/]+/posts/(?:[^/]+/)?(?:pfbid\w+|\d+))"),
    (r"fb\.watch", r"/[\w-]+"),
    (r"(?:www\.)?instagram\.com", r"/(?:share/(?:reel/|p/)?[\w-]+|(?:[\w.]+/)?(?:reel|reels|p)/[\w-]+)"),
    (r"(?:www\.|m\.)?youtube\.com", r"/shorts/[\w-]+"),
    (r"(?:www\.)?tiktok\.com", r"/(?:@[\w.-]+/video/\d+|t/\w+)"),
    (r"(?:vm|vt)\.tiktok\.com", r"/\w+"),
    (r"x\.com", r"/\w+/status/\d+"),
    (r"(?:[\w-]+\.)?pinterest\.(?:com|[a-z]{2}|com?\.[a-z]{2})", r"/pin/(?:[\w-]+--)?\d+"),
    (r"pin\.it", r"/\w+"),
    (r"bsky\.app", r"/profile/[\w.:-]+/post/\w+"),
    (r"streamable\.com", r"/\w+"),
    (r"(?:www\.)?threads\.(?:com|net)", r"/(?:@[\w.-]+/post|t)/[\w-]+"),
]
# Copies of a site that people post in Discord because they play inside the chat. The path stays the same.
_MIRRORS = [
    (r"(?:www\.)?(?:dd|kk|vx|ee|uu|to)instagram\.com|(?:www\.)?instagramez\.com", "www.instagram.com"),
    (r"(?:www\.)?(?:[fv]xtwitter|fixupx|fixvx|twittpr|twitter)\.com|(?:mobile\.twitter|www\.x)\.com", "x.com"),
    (r"(?:www\.)?(?:vxtiktok|tnktok|tfxktok|tiktokez)\.com", "www.tiktok.com"),
    (r"(?:www\.)?facebed\.com", "www.facebook.com"),
]
# Links that may just as well be a photo or plain text
_UNSURE = re.compile(r"facebook\.com/(?:share/(?![rv]/)|groups/|[^/]+/posts/|(?:story|permalink)\.php)"
                     r"|instagram\.com/(?:p/|share/(?!reel/))|//x\.com/|pinterest\.|//pin\.it/|//bsky\.app/"
                     r"|threads\.com/")


def may_be_photo(link):
    """Whether this link has to be looked up before it is known to be a video."""
    return bool(_UNSURE.search(link))


def extract_links(text):
    """Return the unique, cleaned-up video links found in text."""
    found = []
    for raw in re.findall(r"https?://[^\s<>\"']+", text or ""):
        if raw.endswith(("...", "\u2026")):  # shortened for display, so not a usable address
            continue
        try:
            u = urlsplit(raw)
            host = (u.hostname or "").lower()
        except ValueError:
            continue
        if re.fullmatch(r"lm?\.(?:facebook|instagram|threads)\.com", host):  # "leaving Facebook" redirect
            found += [x for x in extract_links(parse_qs(u.query).get("u", [""])[0]) if x not in found]
            continue
        host = next((site for mirror, site in _MIRRORS if re.fullmatch(mirror, host)), host)
        link, page = None, u.path.rstrip("/")
        if host == "youtu.be" or (re.fullmatch(r"(?:www\.|m\.)?youtube\.com", host) and page == "/watch"):
            v = re.match(r"[\w-]{11}(?![\w-])",  # a bracket or full stop of the sentence may follow
                         page[1:] if host == "youtu.be" else parse_qs(u.query).get("v", [""])[0])
            if v and f"https://www.youtube.com/watch?v={v[0]}" not in found:
                found.append(f"https://www.youtube.com/watch?v={v[0]}")
            continue
        facebook = re.fullmatch(r"(?:[\w-]+\.)?facebook\.com", host)
        if facebook and page in ("/watch", "/watch/live", "/video.php"):
            v = parse_qs(u.query).get("v", [""])[0]
            if v.isdigit():
                link = f"https://www.facebook.com/watch/?v={v}"
        elif facebook and page in ("/story.php", "/permalink.php"):
            post, by = (parse_qs(u.query).get(n, [""])[0] for n in ("story_fbid", "id"))
            if re.fullmatch(r"\w+", post) and by.isdigit():
                link = f"https://www.facebook.com{page}?story_fbid={post}&id={by}"
        else:
            for h, p in _PATTERNS:
                m = re.match(p, u.path)
                if re.fullmatch(h, host) and m:
                    path = m.group(0).rstrip("/.")
                    # m.facebook.com and www.facebook.com show the same reel, so use one address for both
                    host = next((f"www.{s}.com" for s in ("youtube", "facebook", "tiktok")
                                 if re.fullmatch(rf"(?:(?!vm|vt)[\w-]+\.)?{s}\.com", host)), host)
                    if "instagram" in host:  # /name/reel/x and /reels/x are the same video as /reel/x
                        host = "www.instagram.com"
                        if not path.startswith("/share/"):  # codes in /share/ links are a different kind
                            path = re.sub(r"^.*/(?:reels?|(p))/", lambda k: f"/{k[1] or 'reel'}/", path)
                    if "threads" in host:  # one post has several addresses, and this one always works
                        host, path = "www.threads.com", "/t/" + path.split("/")[-1]
                    link = f"https://{host}{path}/"
                    break
        if link and link not in found:
            found.append(link)
    return found


# ---------- storage (API key is encrypted for this Windows user) ----------
class _Blob(ctypes.Structure):
    _fields_ = [("n", wt.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, encrypt):
    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    lib = ctypes.windll.crypt32
    fn = lib.CryptProtectData if encrypt else lib.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise OSError("Windows could not encrypt/decrypt the API key")
    try:
        return ctypes.string_at(dst.p, dst.n)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(dst.p, ctypes.c_void_p))


def load_json(name, default):
    for file in (DATA / name, DATA / (name + ".old")):  # the second only exists for the settings
        try:
            value = json.loads(file.read_text("utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):  # for example cut off by a power failure
            logging.warning("%s could not be read", file.name)
            continue
        if isinstance(value, type(default)):
            return value
    return default


def save_json(name, value):
    """Never raises: a full disk or a busy file must not stop what the user is doing."""
    file, tmp = DATA / name, DATA / f"{name}.{threading.get_ident()}.tmp"
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), "utf-8")
        if name == "settings.json" and file.exists() and file.stat().st_size > 2:
            shutil.copy2(file, DATA / (name + ".old"))
        for pause in (0.05, 0.2, 0.5, 0):
            try:
                tmp.replace(file)
                return
            except PermissionError:  # another program, such as a virus scanner, is reading it
                time.sleep(pause)
        logging.warning("%s is in use and could not be saved", name)
    except OSError as e:
        logging.warning("%s could not be saved: %s", name, e)
    tmp.unlink(missing_ok=True)


DEFAULTS = {"interests": "", "topics": [], "ratings": [], "language": "English", "keep_videos": False,
            "cookies": "none", "clipboard": True, "auto": False, "skip_mine": True, "page_button": True, "theme": "system",
            "updates": True}


def new_id():
    return uuid.uuid4().hex[:8]


def load_settings():
    s = {**DEFAULTS, "topics": [], "ratings": [], **load_json("settings.json", {})}
    saved = s.get("keys", [])
    for name, platform in (("key_enc", "google"), ("or_key_enc", "openrouter")):  # as saved before 2.1
        if s.get(name):
            saved = saved + [{"id": new_id(), "platform": platform, "key_enc": s[name]}]
        s.pop(name, None)
    s["keys"] = []
    for k in saved:
        try:
            key = _dpapi(base64.b64decode(k["key_enc"]), False).decode()
            s["keys"].append({**{n: v for n, v in k.items() if n != "key_enc"}, "key": key})
        except (OSError, ValueError, KeyError):
            pass  # encrypted for another Windows account, so it cannot be used here
    return s


def save_settings(s):
    keys = [{**{n: v for n, v in k.items() if n != "key"},
             "key_enc": base64.b64encode(_dpapi(k["key"].encode(), True)).decode()} for k in s.get("keys", [])]
    save_json("settings.json", {**s, "keys": keys})


# ---------- downloading ----------
class _Quiet:
    def debug(self, m): pass
    info = warning = error = debug


class Offline(RuntimeError):
    """No answer from the site. Worth trying again a little later."""


class Outdated(RuntimeError):
    """The site changed, so a newer downloader may be needed."""


def is_long(url):
    """A normal YouTube video. It can be hours long, so it is never summarized without asking."""
    return "youtube.com/watch" in url


def is_youtube(url):
    return "youtube.com/" in url


_loading = threading.RLock()


def _version_in(folder):
    return re.search(r"__version__ = '([\d.]+)'", (folder / "yt_dlp" / "version.py").read_text("utf-8"))[1]


def _own_downloader(folder):
    """The folder with the yt-dlp that came with the app."""
    own = importlib.machinery.PathFinder.find_spec("yt_dlp", [p for p in sys.path if p != str(folder)])
    return Path(own.origin).parent.parent


def _is_newer(folder):
    """Whether the yt-dlp in this folder is newer than the one that came with the app."""
    def version(place):
        return tuple(map(int, _version_in(place).split(".")))
    try:
        return version(folder) > version(_own_downloader(folder))
    except (OSError, TypeError, ValueError, AttributeError):
        return False


def _downloader():
    """yt-dlp, preferring a newer copy fetched by update_downloader()."""
    with _loading:
        if "yt_dlp" in sys.modules:
            return sys.modules["yt_dlp"]
        newer = str(DATA / "downloader")
        if newer not in sys.path and _is_newer(DATA / "downloader"):
            sys.path.insert(0, newer)
        try:
            import yt_dlp
        except Exception:  # a broken update: go back to the copy that came with the app
            if newer not in sys.path:
                raise
            sys.path.remove(newer)
            _unload_downloader()
            import yt_dlp
        return yt_dlp


def _unload_downloader():
    for name in [n for n in sys.modules if n.split(".")[0] == "yt_dlp"]:
        del sys.modules[name]
    importlib.invalidate_caches()


# ---------- new versions of ReelSense ----------
def installed():
    """Whether this copy was put here by the setup, and not run from its source."""
    return (BASE.parent / "Uninstall.exe").exists()


def _numbers(version):
    return tuple(int(n) for n in version.split("."))


def _digest(file):
    with open(file, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_update(stopped=lambda: False):
    """Download the setup of a newer version. Returns (version, file, fingerprint), or None when this is the newest."""
    # The normal pages and not GitHub's API, whose hourly limit is shared by everybody behind one internet address
    pages, folder = f"https://github.com/{REPO}/releases", DATA / "update"
    try:
        with urllib.request.urlopen(f"{pages}/latest", timeout=30) as r:
            tag = re.fullmatch(re.escape(pages) + r"/tag/v(\d+(?:\.\d+){1,3})", r.geturl())  # where it leads to
    except urllib.error.HTTPError as e:
        if e.code == 404:  # nothing published yet
            return None
        raise
    if not tag or _numbers(tag[1]) <= _numbers(VERSION):
        shutil.rmtree(folder, ignore_errors=True)  # the setup that brought this version
        return None
    version, url = tag[1], f"{pages}/download/v{tag[1]}/ReelSense-Setup.exe"
    with urllib.request.urlopen(url + ".sha256", timeout=30) as r:
        wanted = r.read(200).decode("ascii", "replace").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", wanted):
        raise RuntimeError("The update has no fingerprint")
    file = folder / f"ReelSense-Setup-{version}.exe"
    if file.exists() and _digest(file) == wanted:
        return version, file, wanted
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    part = file.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:
        size = 0
        while chunk := r.read(262_144):
            size += len(chunk)
            if stopped() or size > 400_000_000:
                raise InterruptedError
            f.write(chunk)
    if _digest(part) != wanted:
        part.unlink()
        raise RuntimeError("The update was damaged on the way")
    part.replace(file)
    return version, file, wanted


def run_update(file, wanted):
    """Start the downloaded setup. It closes ReelSense, asks Windows for permission, and opens it again."""
    if _digest(file) != wanted:
        file.unlink(missing_ok=True)
        raise RuntimeError("The update was changed after it was downloaded")
    subprocess.Popen([str(file), "/silent", "/open"], cwd=DATA)


def downloader_version():
    return _downloader().version.__version__


def downloader_on_disk():
    """The version that will be used, without loading it: that takes 20 MB, and is only needed for a new reel."""
    newer = DATA / "downloader"
    try:
        return _version_in(newer if _is_newer(newer) else _own_downloader(newer))
    except (OSError, TypeError, AttributeError):
        return downloader_version()


def update_downloader():
    """Fetch the latest yt-dlp from PyPI, check its fingerprint, and use it. Returns its version."""
    with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=30) as r:
        info = json.load(r)
    latest = info["info"]["version"]
    if latest == downloader_version():
        return latest
    wheel = next(u for u in info["urls"] if u["filename"].endswith("-py3-none-any.whl"))
    if not wheel["url"].startswith("https://files.pythonhosted.org/"):
        raise RuntimeError("Unexpected download address")
    with urllib.request.urlopen(wheel["url"], timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("The update was damaged on the way. Try again.")
    target, fresh = DATA / "downloader", DATA / "downloader.new"
    shutil.rmtree(fresh, ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(data)).extractall(fresh)
    with _loading:
        shutil.rmtree(target, ignore_errors=True)
        fresh.replace(target)
        _unload_downloader()
        return downloader_version()


FORMAT = "best[ext=mp4][protocol^=http][protocol!*=dash]/best[ext=mp4]/best"


def _ydl(settings, **extra):
    yt_dlp = _downloader()
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Quiet(),
            "noplaylist": True, "playlist_items": "1", "socket_timeout": 20,
            # Single files only, so ffmpeg is not needed. Streams come last: they are not saved as proper MP4.
            "format": FORMAT,
            "format_sort": ["res:720", "vcodec:h264", "+size"],  # small files upload faster
            "max_filesize": MAX_MB * 1024 * 1024}
    if settings.get("cookies", "none") != "none":
        opts["cookiesfrombrowser"] = (settings["cookies"],)
    opts.update(extra)
    return yt_dlp.YoutubeDL(opts)


def _problem(e):
    """The downloader's error as something the user can understand and the app can act on."""
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")

    def says(pattern):
        return re.search(pattern, msg, re.I)
    if says(r"no video could be found|there is no video|no video formats|unsupported url|^\[generic\]"):
        return RuntimeError("This link does not lead to a video. It may be a photo, or deleted.")
    if says(r"empty media response|no video found|\bprivate\b|HTTP Error 404|no longer available"):
        return RuntimeError("This reel was removed, or only its followers can see it. If you can open it in Firefox, "
                            "turn on the Firefox sign-in in Settings.")
    if says(r"age.restricted|confirm your age"):
        return RuntimeError("This reel has an age limit, so it needs a login. If you can open it in Firefox, turn on the "
                            "Firefox sign-in in Settings.")
    if says(r"requires authentication|authentication is required|--cookies|log ?in|registered users"):
        return RuntimeError("This reel needs a login. If you can open it in Firefox, turn on the Firefox sign-in in "
                            "Settings.")
    if says(r"blocked from accessing|not available in your"):
        return RuntimeError("This video is not available in your country.")
    if says(r"HTTP Error (?:429|5\d\d)|too many requests"):
        return Offline("The site is busy right now. Try again in a few minutes.")
    if says(r"getaddrinfo|timed out|urlopen|connection|IncompleteRead|resolve host|network is unreachable"):
        return Offline("No connection to the site. Check your internet and try again.")
    if says(r"cannot parse|unable to extract|please report|requested format"):
        return Outdated("The site changed something and the downloader cannot read it yet. Try again in a day or two.")
    return RuntimeError(msg.split("; please report")[0][:220])


def _first(info):
    """The first video of a post that holds several."""
    return next(iter(info.get("entries") or []), None) or info


_VIEWS = re.compile(r"^[\d.,KMB]+ (?:views|reactions|comments|likes|shares)\b[^|]*\|\s*")  # Facebook starts its titles with counts


def _caption(info):
    """What the poster wrote, which often says what the video itself does not show."""
    title, text = _VIEWS.sub("", info.get("title") or ""), (info.get("description") or "").strip()
    if title and not re.match(r"(?:Video|Reel) by ", title) and title[:40] not in text:
        text = f"{title}\n{text}"
    return text.strip()[:1500]


def _popular(info):
    """Such as "119,394 likes and 856 comments"; empty when the site does not say."""
    counts = [(info.get(key), word) for key, word in (("view_count", "views"), ("like_count", "likes"),
                                                       ("comment_count", "comments"), ("repost_count", "shares"))]
    parts = [f"{n:,} {word}" for n, word in counts if isinstance(n, int) and n > 0]
    reactions = re.search(r"([\d.,]+[KMB]?) reactions", info.get("title") or "")
    if reactions:
        parts.append(reactions[0])
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def _about(info):
    return {"caption": _caption(info), "popular": _popular(info)}


# ---------- Threads, which the downloader does not know ----------
_BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/143.0.0.0 Safari/537.36",  # without these the page comes without its posts
            "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}


def _is_threads(url):
    return url.startswith("https://www.threads.com/")


def _dicts(value):
    """Every dict inside parsed JSON."""
    todo = [value]
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            yield value
            todo += value.values()
        elif isinstance(value, list):
            todo += value


def _threads_post(url):
    """(the post, the part of it that holds the video), read from the public page of the post."""
    code = url.rstrip("/").split("/")[-1]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=_BROWSER), timeout=20) as r:
            page = r.read(12_000_000).decode("utf-8", "replace")
    except Exception as e:
        raise _problem(e) from e
    post = None
    for block in re.findall(r'<script type="application/json"[^>]*>(.*?)</script>', page, re.S):
        if code in block and "video_versions" in block:
            try:  # the page also holds replies and suggestions, so look for this very post
                found = [d for d in _dicts(json.loads(block)) if d.get("code") == code and "video_versions" in d]
            except ValueError:
                continue
            post = max([*found, *([post] if post else [])], key=len, default=None)
    if not post:
        raise RuntimeError("This Threads post was removed, or only people who are signed in can see it.")
    more = post.get("text_post_app_info") or {}
    parts = [post, *(post.get("carousel_media") or []), more.get("linked_inline_media"),
             (more.get("share_info") or {}).get("quoted_post")]
    for part in parts:
        if part and part.get("video_versions"):
            return post, part
    raise RuntimeError("This link does not lead to a video. It may be a photo or text.")


def _threads_info(post, part):
    """The same facts the downloader gives for other sites."""
    more = post.get("text_post_app_info") or {}
    length = re.search(r'mediaPresentationDuration="PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?"',
                       part.get("video_dash_manifest") or "")
    hours, minutes, seconds = (float(n or 0) for n in length.groups()) if length else (0, 0, 0)
    pictures = (part.get("image_versions2") or {}).get("candidates") or [{}]
    return {"description": (post.get("caption") or part.get("caption") or {}).get("text") or "",
            "uploader": (post.get("user") or {}).get("username") or "",
            "duration": hours * 3600 + minutes * 60 + seconds, "thumbnail": pictures[0].get("url"),
            "like_count": post.get("like_count"), "comment_count": more.get("direct_reply_count"),
            "repost_count": more.get("repost_count"), "extractor_key": "Threads", "id": post["code"]}


def _threads_download(url, item_id, on_progress):
    post, part = _threads_post(url)
    path, size = VIDEOS / f"{item_id}.mp4", 0
    try:
        with urllib.request.urlopen(part["video_versions"][0]["url"], timeout=20) as r, open(path, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            while chunk := r.read(262_144):
                size += len(chunk)
                if max(size, total) > MAX_MB * 1024 * 1024:
                    raise RuntimeError(f"This video is larger than {MAX_MB} MB.")
                f.write(chunk)
                on_progress(int(100 * size / total) if total > 8_000_000 else 0)
        if size < total:
            raise Offline("The connection broke off. Try again.")
    except BaseException as e:
        path.unlink(missing_ok=True)  # half a video is of no use
        if isinstance(e, (RuntimeError, InterruptedError)) or not isinstance(e, Exception):
            raise
        raise _problem(e) from e
    return path, _about(_threads_info(post, part))


def preview(url, settings):
    """Title and length only; does not download the video."""
    if _is_threads(url):
        return _facts(_threads_info(*_threads_post(url)))
    try:
        with _ydl(settings, socket_timeout=12, extractor_retries=1, format="best*/bestaudio") as y:
            i = _first(y.extract_info(url, download=False))
    except Exception as e:
        raise _problem(e) from e
    return _facts(i)


def _facts(i):
    title = i.get("title") or ""
    if not title or re.match(r"(?:Video|Reel) by ", title):  # Instagram: the caption says more
        title = i.get("description") or title or "Untitled video"
    title = _VIEWS.sub("", " ".join(title.split()))
    return {"title": title[:140],
            "by": i.get("uploader") or "", **_about(i), "seconds": int(i.get("duration") or 0),
            "thumb": i.get("thumbnail") or "",
            "video": f"{i.get('extractor_key', '')}:{i.get('id', '')}"}


def fetch_thumb(url, item_id):
    """Save the preview picture; returns whether it worked (a missing picture is not an error)."""
    if not url.startswith("https://"):
        return False
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            data = r.read(3_000_000)
        (DATA / "thumbs").mkdir(parents=True, exist_ok=True)
        thumb_path(item_id).write_bytes(data)
        return True
    except Exception:  # whatever is wrong with the picture, the reel itself is fine
        return False


def thumb_path(item_id):
    return DATA / "thumbs" / f"{item_id}.img"


def download(url, item_id, settings, on_progress=lambda percent: None):
    """Returns the path of the video and what the site says about it. on_progress may raise InterruptedError to stop."""
    VIDEOS.mkdir(parents=True, exist_ok=True)
    if _is_threads(url):
        return _threads_download(url, item_id, on_progress)

    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        on_progress(int(100 * d.get("downloaded_bytes", 0) / total) if total > 8_000_000 else 0)
    # Facebook's "sd" file is up to ten times smaller, and the AI summarizes it just as well
    wanted = FORMAT if settings.get("keep_videos") else "sd/" + FORMAT
    done = False
    try:
        with _ydl(settings, format=wanted, outtmpl=str(VIDEOS / f"{item_id}.%(ext)s"), progress_hooks=[hook]) as y:
            i = _first(y.extract_info(url, download=True))
            path = Path((i.get("requested_downloads") or [{}])[0].get("filepath")
                        or y.prepare_filename(i))
        done = path.exists()
    except InterruptedError:
        raise
    except Exception as e:
        raise _problem(e) from e
    finally:
        if not done:  # half a video is of no use
            for part in VIDEOS.glob(f"{item_id}.*"):
                part.unlink(missing_ok=True)
    if not done:
        raise RuntimeError(f"This video is larger than {MAX_MB} MB.")
    return path, _about(i)


def video_seconds(path):
    """Length from the MP4 header, or 0. Some sites do not say how long a reel is."""
    data = path.read_bytes()
    at = data.find(b"mvhd")
    try:
        if at < 0:
            return 0
        if data[at + 4]:  # version 1 uses 64-bit times
            scale, length = struct.unpack(">IQ", data[at + 24:at + 36])
        else:
            scale, length = struct.unpack(">II", data[at + 16:at + 24])
        return round(length / scale) if scale and length / scale < 6 * 3600 else 0
    except (struct.error, IndexError):
        return 0


def keep(path, title):
    """Move a finished download to the user's Videos folder under a readable name."""
    KEPT.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or "Reel"
    target, n = KEPT / (name + path.suffix), 2
    while target.exists():
        target, n = KEPT / f"{name} ({n}){path.suffix}", n + 1
    shutil.move(path, target)


def drop_thumbs(wanted):
    """Remove the pictures of reels that are no longer listed."""
    for file in (DATA / "thumbs").glob("*.img"):
        if file.stem not in wanted:
            file.unlink(missing_ok=True)


def clear_temp():
    shutil.rmtree(VIDEOS, ignore_errors=True)
