"""ReelSense: a side card that collects reels from the chat you are in and tells you what to watch."""
import ctypes
import ctypes.wintypes as wt
import logging
import logging.handlers
import math
import os
import re
import sys
import threading
import time
import uuid
import webbrowser
import winreg
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import ai
import bridge
import chat_reader
import core
import floating
from card import BUSY, CARD_W, SHADOW, WAITING, SideCard, plural, verdict
from widgets import EdgeTab, logo_pixmap

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WAITS = {"limit": "Free limit per minute reached. Continuing", "busy": "The AI is busy. Trying again",
         "offline": "No internet connection. Trying again"}
THEMES = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}


def starts_with_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, core.NAME)[0])
    except OSError:
        return False


def set_start_with_windows(on):
    if on == starts_with_windows():
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            command = " ".join(f'"{part}"' for part in core.start_command())
            winreg.SetValueEx(k, core.NAME, 0, winreg.REG_SZ, command)
        else:
            winreg.DeleteValue(k, core.NAME)


class App(QObject):
    chat_seen = Signal(object, str, object)
    item_update = Signal(str, object)
    keys_result = Signal(object, str, bool)  # key, message, whether to add it
    key_checked = Signal(str, bool)  # message, whether the key was added
    models_loaded = Signal()
    extension_seen = Signal(str, object)
    links_placed = Signal(object, object)  # where the links of the open chat are on the screen
    page_asked = Signal(str)  # address of a reel whose button was clicked in the browser
    looked_up = Signal(str, str, object)  # address, chat, details (None: no answer from the site)
    judged = Signal(str, object)  # address and whether it is a video (None: no answer from the site)
    updated = Signal(str)
    update_found = Signal(object, str)  # (version, file, fingerprint) or None, and a text for the settings page

    def __init__(self, live=True):
        super().__init__()
        self.settings = core.load_settings()
        if self.settings["cookies"] != "firefox":
            self.settings["cookies"] = "none"
        self.items = core.load_json("items.json", [])
        for it in self.items:
            if it["status"] in BUSY:
                it["status"] = "done" if "score" in it else "new"
            it.pop("wait", None)
            # tidy addresses saved by earlier versions
            it["url"] = next(iter(core.extract_links(it["url"])), it["url"])
        for n, it in enumerate(self.items):
            it.setdefault("at", -n)  # from before 2.4: keep the order, below everything new
        self.seen = core.load_json("seen.json", []) or [i["url"] for i in self.items]
        self.seen = [next(iter(core.extract_links(u)), u) for u in self.seen]
        self.chat, self.target, self.open = "", 0, False
        self.chat_links, self.batch, self.removed, self.run = 0, 0, [], 0
        self.downloader = "not loaded yet"
        self.update, self.told = None, ""  # a newer version that is ready to install
        self.update_found.connect(self._update_found)
        self.closing, self.refreshed, self.refresh_lock = threading.Event(), 0, threading.Lock()
        self.failed_looks, self.last_copy, self.own_copy = {}, ("", 0), ""
        self.looked_up.connect(self._looked_up)
        self.videos, self.asked_about, self.last_places = {}, {}, ([], (0, 0, 0, 0))  # for the buttons in chats
        self.judged.connect(self._judged)
        self.page_asked.connect(self._summarize_from_page)
        self.previews, self.worker = ThreadPoolExecutor(3), ThreadPoolExecutor(2)
        self.watcher = chat_reader.ChatWatcher(self.chat_seen.emit, on_places=self.links_placed.emit)
        self.watcher.marking = self.settings["page_button"]
        self.links_placed.connect(self.on_places)
        self.buttons, self.bubble, self.here = {}, None, {}  # buttons in chat apps; links of the open chat
        self.chat_seen.connect(self.on_chat)
        self.item_update.connect(self.on_update)
        self.keys_result.connect(self._keys_result)
        self.edge_since, self.near_since, self.screen_name = None, None, ""
        self.area, self.full, self.spot = QRect(), False, QRect()
        self.pointed, self.pointed_at = None, 0  # where the pointer is, and since when
        self.pointer = QTimer(self, interval=16, timeout=self.track)
        self.pointer.setTimerType(Qt.PreciseTimer)
        self.from_extension = {}  # chat name -> (time, links)
        self.extension_seen.connect(self.on_extension)
        self._theme()
        self.tab = EdgeTab()
        self.tab.clicked.connect(self.open_card)
        self.tab.dropped.connect(self._tab_dropped)
        self.card = SideCard(self)
        self.tab._click_through(True)
        self.card.winId()  # create the window now so the first opening is not slower
        self._tray()
        self.changed()
        self.open_event = self.quit_event = None
        if live:
            core.clear_temp()
            core.drop_thumbs({i["id"] for i in self.items})
            self.open_event, self.quit_event = (kernel32.CreateEventW(None, False, False, n)
                                                for n in (OPEN_EVENT, QUIT_EVENT))
            self.previews.submit(self._load_downloader)
            self.previews.submit(ai.refresh_platforms)
            for it in [i for i in self.items if i["status"] == "new" and not i["title"]][:20]:
                self._run(self.previews, it["id"], self._preview, it["url"], dict(self.settings))
            self.watcher.start()
            self.bridge = bridge.start(self.extension_seen.emit, on_ask=self.on_ask)
            if not self.bridge:
                logging.warning("Port %s is taken, so the browser extension cannot connect", bridge.PORT)
            clip = QGuiApplication.clipboard()
            clip.dataChanged.connect(self._copied)
            self.timer = QTimer(self, interval=120, timeout=self.follow)
            self.timer.start()
            self.follow()
            self.pointer.start()
            if core.installed():
                threading.Thread(target=self._watch_updates, daemon=True).start()

    def _tray(self):
        self.tray = QSystemTrayIcon(QIcon(logo_pixmap(32)), self)
        self.menu = QMenu()
        self.menu.addAction("Open ReelSense", self.open_card)
        self.menu.addAction("Settings", self.open_settings)
        pause = QAction("Pause reading chats", self.menu, checkable=True)
        pause.toggled.connect(self._pause)
        self.menu.addAction(pause)
        self.menu.addSeparator()
        self.menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda why: self.open_card() if why == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self.open_card)
        self.tray.show()

    def _pause(self, on):
        self.watcher.paused = on
        self.from_extension.clear()
        self.on_chat(0, "", [])
        self.card.render_list()

    def watcher_paused(self):
        return self.watcher.paused

    # ----- settings -----
    def save(self, **changes):
        if self.card.filling:
            return
        self.settings.update(changes)
        core.save_settings(self.settings)
        self.watcher.marking = self.settings["page_button"]
        if "theme" in changes:
            self._theme()
        if "no_taste_tip" in changes:
            self.card.render_list()

    def _theme(self):
        QGuiApplication.styleHints().setColorScheme(THEMES.get(self.settings["theme"], Qt.ColorScheme.Unknown))

    def set_topic(self, name, on):
        topics = [t for t in self.settings["topics"] if t != name]
        self.save(topics=topics + [name] if on else topics)

    def autostart(self):
        return starts_with_windows()

    def set_autostart(self, on):
        if not self.card.filling:
            set_start_with_windows(on)

    def add_key(self, platform, key, paid=False):
        """Test a new key in the background, then put it at the end of the list."""
        entry = {"id": core.new_id(), "platform": platform, "key": key, "paid": paid}
        if any(k["key"] == key and k["platform"] == platform for k in self.settings["keys"]):
            self.key_checked.emit("This key is already in your list.", False)
            return

        def job():
            try:
                self.keys_result.emit(entry, ai.check_key(entry), True)
            except ai.KeyRejected as e:
                self.keys_result.emit(entry, str(e), False)
            except Exception as e:
                self.keys_result.emit(entry, f"Added, but it could not be tested. {e}", True)
        threading.Thread(target=job, daemon=True).start()

    def _keys_result(self, entry, message, keep):
        if keep:
            self.save(keys=self.settings["keys"] + [entry])
        self.key_checked.emit(message, keep)

    def move_key(self, key_id, step):
        keys = list(self.settings["keys"])
        at = next(n for n, k in enumerate(keys) if k["id"] == key_id)
        to = min(max(at + step, 0), len(keys) - 1)
        keys.insert(to, keys.pop(at))
        self.save(keys=keys)

    def remove_key(self, key_id):
        self.save(keys=[k for k in self.settings["keys"] if k["id"] != key_id])
        ai.usage.forget(key_id)

    def allow_paid(self, key_id, on):
        self.save(keys=[{**k, "paid": on} if k["id"] == key_id else k for k in self.settings["keys"]])

    def load_models(self):
        """Ask Google which models each key has, so the AI keys page can list them. Uses no requests."""
        def job(entries):
            for k in entries:
                try:
                    ai.gemini_models(k["key"])
                except ai.KeyRejected as e:
                    ai.usage.reject(k["id"], str(e))
                except Exception as e:
                    logging.info("Could not list the models of a key: %s", e)
            self.models_loaded.emit()
        entries = [k for k in self.settings["keys"] if k["platform"] == "google" and not ai.usage.problem(k["id"])]
        threading.Thread(target=job, args=(entries,), daemon=True).start()

    def retry_keys(self):
        """Forget which limits were reached, and test rejected keys again on their next use."""
        ai.usage.forget()

    def _load_downloader(self):
        try:
            self.downloader = core.downloader_on_disk()
        except Exception:
            logging.exception("The downloader did not load")
            self.downloader = "has a problem"

    # ----- new versions -----
    def _watch_updates(self):
        pause = 20  # let Windows finish signing in first
        while not self.closing.wait(pause):
            pause = 6 * 3600
            if self.settings["updates"]:  # also when one is waiting, as there may be a newer one by now
                self.look_for_update()

    def look_for_update(self):
        """Runs in the background: get the newest version if there is one."""
        try:
            found = core.fetch_update(self.closing.is_set)
            self.update_found.emit(found, "" if found else "You have the newest version")
        except InterruptedError:
            pass
        except Exception as e:
            logging.info("Could not look for a new version: %s", e)
            self.update_found.emit(None, "Could not check, try again later")

    def _update_found(self, found, text):
        if found:
            self.update = found
            if self.told != found[0] and not self.open:
                self.tray.showMessage(f"ReelSense {found[0]} is ready", "Open ReelSense and choose Update.")
            self.told = found[0]
            self.card.render_list()
        self.card.show_update(text)

    def install_update(self):
        try:
            core.run_update(*self.update[1:])
            self.card.show_toast("Updating. Choose Yes when Windows asks.")
        except Exception as e:
            logging.warning("The update did not start: %s", e)
            self.update = None
            self.card.show_toast("The update did not start. It is downloaded again later.")
            self.card.render_list()

    def update_downloader(self):
        def job():
            try:
                before, now = core.downloader_version(), core.update_downloader()
                self.downloader = now
                self.updated.emit("Already up to date" if before == now else "Updated")
            except Exception:
                logging.exception("Downloader update failed")
                self.updated.emit("Update failed, try again")
        threading.Thread(target=job, daemon=True).start()

    # ----- chats -----
    def extension_ok(self):
        return time.time() - self.settings.get("extension", 0) < 14 * 86400

    def needs_extension(self):
        return (self.chat in bridge.CHATS and not self.chat_links and not self.extension_ok() and self.target
                and chat_reader.exe_name(chat_reader.window_pid(self.target)) in chat_reader.BROWSERS)

    def on_extension(self, chat, links):
        """Links from the browser extension; an empty chat name only means the extension is there."""
        if time.time() - self.settings.get("extension", 0) > 3600:
            self.settings["extension"] = int(time.time())
            core.save_settings(self.settings)
            self.card.refresh_status()
            self.card.render_list()
        if chat and not self.watcher.paused:
            self.from_extension[chat] = (time.monotonic(), links)
            if chat == self.chat and any(b.wanted for b in self.buttons.values()):
                self.on_places(*self.last_places)  # the page shows its own buttons
            self.add_links(links, chat)

    def on_ask(self, ask, url):
        """Answer the button on a reel in the browser. Runs on the bridge's thread, so it only reads."""
        if ask == "settings":
            return {"button": self.settings["page_button"]}
        if not url or not self.settings["page_button"]:
            return None
        if ask == "summarize":
            self.page_asked.emit(url)
            return {"status": "queued"}
        return self._state(url)

    def _state(self, url):
        """What a button next to this reel should show."""
        it = self._same_reel(url)
        if not it:
            return {"status": "new"}
        answer = {"status": it["status"]}
        if it["status"] == "done":
            answer.update({k: it.get(k, "") for k in ("score", "summary", "reason")}, verdict=verdict(it["score"]))
        elif it["status"] == "error":
            answer["error"] = it.get("error", "Something went wrong")
        elif it["status"] in BUSY:
            answer["text"] = it.get("wait") or {"queued": "Waiting its turn", "downloading": "Downloading",
                                                "summarizing": "AI is watching it"}[it["status"]]
        return answer

    def _same_reel(self, url):
        """The listed reel with the same site and id: one reel can have several addresses."""
        def key(address):
            if "story_fbid=" in address:  # ends with the number of the page, which all its posts share
                return address
            return address.split("/")[2], re.split("[/=]", address.rstrip("/"))[-1]
        wanted = key(url)
        return next((i for i in list(self.items) if any(wanted == key(u) for u in (i["url"], *i.get("also", ())))), None)

    def _summarize_from_page(self, url):
        it = self._same_reel(url)
        if not it:
            s, chat = self.here.get(url), self.chat  # clicked in a chat, so the sender may be known
            for name, (at, links) in self.from_extension.items():
                if not s and time.monotonic() - at < 8:
                    s, chat = next((x for x in links if x.url == url), None), name
            facts = {"from": s.sender, "sent": round(s.sent), "day_known": s.day_known} if s else {}
            it = self._new_item(url, chat if s else "Browser", {"at": time.time(), **facts})
            if url not in self.seen:
                self.seen.append(url)
                core.save_json("seen.json", self.seen[-5000:])
            self._run(self.previews, it["id"], self._preview, url, dict(self.settings))
        if not self.has_key():
            it.update(status="error", error="Add a free AI key in ReelSense first.")
            self.changed()
            self.card.show_keys()
            self.open_card()
        elif it["status"] != "done":
            self.start([it])
            it.pop("fresh", None)  # the answer appears on the page, so no notification

    # ----- buttons in chat apps -----
    def on_places(self, places, area):
        """Put a button next to every link that is visible in the open chat."""
        def on_screen(box):
            left, top, right, bottom = box
            for s in QGuiApplication.screens():  # Windows counts in pixels, Qt in scaled units
                g, k = s.geometry(), s.devicePixelRatio()
                if g.x() <= (left + right) / 2 < g.x() + g.width() * k \
                        and g.y() <= (top + bottom) / 2 < g.y() + g.height() * k:
                    return QRect(round(g.x() + (left - g.x()) / k), round(g.y() + (top - g.y()) / k),
                                 round((right - left) / k), round((bottom - top) / k))
            return QRect()
        self.last_places = places, area
        if not self.settings["page_button"] or self._extension_reads(self.chat):  # then the page has its own buttons
            places = []
        places = [(url, on_screen(box), leftwards) for url, box, leftwards in places if self._is_video(url)]
        room, count, wanted = on_screen(area), {}, {}
        for url, spot, leftwards in floating.arrange([p for p in places if not p[1].isEmpty()], room):
            count[url] = count.get(url, 0) + 1
            wanted[url, count[url]] = spot, leftwards
        for key, b in list(self.buttons.items()):
            if key not in wanted:
                b.leave()
                if len(self.buttons) > 40 and not b.isVisible():
                    self.buttons.pop(key).deleteLater()
        for key, (spot, leftwards) in wanted.items():
            b = self.buttons.get(key)
            if not b:
                b = self.buttons[key] = floating.ReelButton(key[0])
                b.clicked.connect(lambda b=b: self._button_clicked(b))
            b.set_state(self._state(b.url))
            b.put(spot, leftwards)
        self._refresh_bubble()

    def _is_video(self, url):
        """Whether to put a button next to this link. Also for reels that were removed or that the user sent."""
        if self._same_reel(url) or not core.may_be_photo(url):
            return True
        if url not in self.videos and self.asked_about.get(url, 0) < 3:
            self.asked_about[url] = self.asked_about.get(url, 0) + 1
            self.videos[url] = None  # being looked up
            self.previews.submit(self._judge, url, dict(self.settings))
        return bool(self.videos.get(url))

    def _judge(self, url, settings):
        try:
            self.judged.emit(url, bool(core.preview(url, settings)))
        except core.Offline:
            self.judged.emit(url, None)
        except Exception:
            self.judged.emit(url, False)

    def _judged(self, url, video):
        if video is None:
            self.videos.pop(url, None)
            return
        self.videos[url] = video
        if video:
            self.on_places(*self.last_places)

    def _button_clicked(self, b):
        state = self._state(b.url)
        if state["status"] == "done":
            showing = self.bubble and self.bubble.url == b.url
            self.bubble.shut() if showing else self._tell(b, state)
        elif state["status"] not in BUSY:
            if self.bubble:
                self.bubble.shut()
            b.asked = True
            self._summarize_from_page(b.url)

    def _tell(self, b, state):
        self.bubble = self.bubble or floating.Bubble()
        screen = QGuiApplication.screenAt(b.spot.center()) or QGuiApplication.primaryScreen()
        self.bubble.tell(b.url, state, b.geometry(), screen.availableGeometry())

    def _refresh_buttons(self):
        for b in self.buttons.values():
            state = self._state(b.url)
            b.set_state(state)
            if b.asked and state["status"] not in BUSY:
                b.asked = False
                if b.wanted and state["status"] in ("done", "error"):
                    self._tell(b, state)
        self._refresh_bubble()

    def _refresh_bubble(self):
        """The bubble goes when its button does: after scrolling, switching windows or removing the reel."""
        if self.bubble and self.bubble.url and not any(
                b.wanted and b.url == self.bubble.url and b.state["status"] in ("done", "error")
                for b in self.buttons.values()):
            self.bubble.shut()

    def _extension_reads(self, name):
        """Whether the browser extension is reading the chat in front right now."""
        return (time.monotonic() - self.from_extension.get(name, (-99, []))[0] < 8 and self.target
                and chat_reader.exe_name(chat_reader.window_pid(self.target)) in chat_reader.BROWSERS)

    def on_chat(self, hwnd, name, links):
        self.target = hwnd
        if name == "Instagram" and self.extension_ok():
            links = []  # only the extension knows who sent what there; a reel opened from the chat has a link too
        if self._extension_reads(name):
            extra = {s.url: s for s in self.from_extension[name][1]}
            links = [s if s.sender else extra.get(s.url, s) for s in links]
            here = {s.url for s in links}
            links += [s for s in extra.values() if s.url not in here]
        self.here = {s.url: s for s in links}
        renamed = (name, len(links)) != (self.chat, self.chat_links)
        self.target, self.chat, self.chat_links = hwnd, name, len(links)
        if not self.add_links(links, name) and renamed:
            self.card.render_list()

    def _copied(self):
        text, now = QGuiApplication.clipboard().text(), time.monotonic()
        again = text == self.last_copy[0] and now - self.last_copy[1] < 2  # Windows reports one copy several times
        self.last_copy = text, now
        if self.settings["clipboard"] and text != self.own_copy and not again and len(text) < 100_000:
            links = core.extract_links(text)
            here = {i["url"] for i in self.items}
            # copying a link on purpose brings back a reel that was removed earlier
            self.seen = [u for u in self.seen if u not in links or u in here]
            self.add_links([core.Shared(link) for link in links], "Copied")

    def add_links(self, links, chat):
        """Add the links that are new. links: list of Shared in the order of the chat, oldest first."""
        known, here = set(self.seen), {i["url"]: i for i in self.items}
        new, looking, learned = [], False, False
        above = time.time()  # the moment of the message below the current one
        for s in reversed(links):
            if s.sender == "You" and self.settings["skip_mine"]:
                it = here.get(s.url)
                if not it:
                    continue
                if it["status"] == "new" and not it["picked"] and it["chat"] == chat and it.get("from", "") in ("", "You"):
                    self.items.remove(it)  # listed before it was clear who sent it
                    self.seen = [u for u in self.seen if u != s.url]  # a friend may still send it
                    learned = True
                    continue
            facts = {"from": s.sender, "sent": round(s.sent), "day_known": s.day_known} if s.sent else \
                {"from": s.sender} if s.sender else {}
            at = above - 0.001  # several reels can have the same minute
            if s.sent and s.day_known:
                at = min(at, s.sent)
            it = here.get(s.url)
            if it:
                if it["chat"] != chat and (it.get("sent") or chat == "Copied"):  # keep the chat it was found in
                    above = min(above, at)
                    continue
                better = {k: v for k, v in {**facts, "chat": chat}.items() if it.get(k) != v}
                if s.sent and s.day_known:
                    better.update({"at": at} if abs(it["at"] - at) > 1 else {})
                elif it.get("day_known"):  # an exact time is known already
                    better.pop("sent", None)
                    better.pop("day_known", None)
                if better:
                    it.update(better)
                    learned = True
                above = it["at"]
                continue
            if s.url in known:
                continue  # removed by the user, or not a video
            above = at
            self.seen.append(s.url)
            facts["at"] = at
            if core.may_be_photo(s.url):  # only listed once it turns out to be a video
                looking = True
                self.previews.submit(self._look_up, s.url, chat, dict(self.settings), facts)
                continue
            it = self._new_item(s.url, chat, facts)
            new.append(it)
            self._run(self.previews, it["id"], self._preview, s.url, dict(self.settings))
        if new or looking:
            self.seen = self.seen[-5000:]
            core.save_json("seen.json", self.seen)
        if new:
            self._listed(new)
        elif learned:
            self.changed()
        return len(new)

    def _new_item(self, url, chat, facts):
        it = {"id": uuid.uuid4().hex, "url": url, "status": "new", "title": "", "by": "",
              "seconds": 0, "picked": False, "chat": chat, **facts}
        self.items.insert(0, it)
        return it

    def _listed(self, new):
        now = [i for i in new if not core.is_long(i["url"])]
        if now and self.settings["auto"] and self.has_key():
            self.start(now)
        else:
            self.changed()

    def _look_up(self, url, chat, settings, facts):
        try:
            info = self._patiently(lambda: core.preview(url, settings))
        except core.Offline:
            info = None
        except (RuntimeError, InterruptedError):
            return  # a photo or text, so there is nothing to show
        except Exception:
            logging.exception("Could not look up a link")
            return
        self.looked_up.emit(url, chat, info and {**info, **facts})

    def _looked_up(self, url, chat, info):
        if info is None:  # look again the next time the link is on screen, but not forever
            self.failed_looks[url] = self.failed_looks.get(url, 0) + 1
            if self.failed_looks[url] < 3 and url in self.seen:
                self.seen.remove(url)
            return
        twin = self._twin(info["video"])
        if twin:
            twin.setdefault("also", []).append(url)
            return
        thumb = info.pop("thumb", "")
        it = self._new_item(url, chat, info)
        self._run(self.previews, it["id"], lambda item_id: self.item_update.emit(
            item_id, {"thumb_file": core.fetch_thumb(thumb, item_id)}))
        self._listed([it])

    def _twin(self, video, but=None):
        """The listed reel that is this same video, shared through a different link."""
        if len(video) < 2 or video.endswith(":"):
            return None
        return next((i for i in self.items if i.get("video") == video and i is not but), None)

    def _patiently(self, fn, waits=(3, 12), stopped=lambda: False, tell=lambda text: None):
        """Run fn, trying again after a short wait when the site does not answer."""
        for seconds in (*waits, None):
            try:
                return fn()
            except core.Offline:
                if seconds is None:
                    raise
            tell("No answer from the site. Trying again")
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                if self.closing.wait(0.2) or stopped():
                    raise InterruptedError

    # ----- background work -----
    def _run(self, pool, item_id, fn, *args):
        def job():
            try:
                fn(item_id, *args)
            except InterruptedError:
                pass
            except Exception as e:
                if not isinstance(e, RuntimeError):
                    logging.exception("Problem with a reel")
                self.item_update.emit(item_id, {"status": "error", "error": str(e)})
        pool.submit(job)

    def _preview(self, item_id, url, settings):
        try:
            info = self._patiently(lambda: core.preview(url, settings))
        except RuntimeError as e:
            self.item_update.emit(item_id, {"note": str(e)})
            return
        info["thumb_file"] = core.fetch_thumb(info.pop("thumb", ""), item_id)
        self.item_update.emit(item_id, info)

    def _process(self, item_id, url, settings, run, title, length):
        def tell(**update):
            if run != self.run:  # the user pressed Stop
                raise InterruptedError
            self.item_update.emit(item_id, update)
        tell(status="downloading")
        path = None
        try:
            if core.is_youtube(url):  # Google opens YouTube links by itself; no download needed
                source, about = url, self._about(item_id, url, settings)
            else:
                path, about = self._download(url, f"{item_id}-{run}", settings, tell, lambda: run != self.run)
                source = path
                seconds = core.video_seconds(path)
                if seconds:
                    tell(seconds=seconds)
            tell(status="summarizing")
            result = ai.summarize(
                source, settings, stopped=lambda: run != self.run, seconds=length() or about.get("seconds") or 0,
                about=about, on_wait=lambda seconds, why: tell(wait=f"{WAITS[why]} in {seconds} seconds"))
            tell(**result, status="done")
            if path and settings["keep_videos"]:
                core.keep(path, title())
        except InterruptedError:
            raise
        except Exception:
            if run != self.run:
                raise InterruptedError from None
            raise
        finally:
            if path:
                path.unlink(missing_ok=True)

    def _about(self, item_id, url, settings):
        """The caption and popularity of a YouTube video, which the AI opens by itself without it."""
        it = self._find(item_id)
        if it and "popular" in it:
            return it
        try:
            return core.preview(url, settings)
        except RuntimeError:
            return {}  # the video alone will do

    def _download(self, url, name, settings, tell, stopped):
        shown = 0

        def progress(percent):
            nonlocal shown
            if stopped():
                raise InterruptedError
            if percent >= shown + 10:
                shown = percent
                tell(wait=f"Downloading, {percent}%")

        def attempt():
            return self._patiently(lambda: core.download(url, name, settings, progress), stopped=stopped,
                                   tell=lambda text: tell(wait=text))
        try:
            return attempt()
        except core.Outdated:
            tell(wait="Updating the downloader")
            if not self._newer_downloader():
                raise
            return attempt()

    def _newer_downloader(self):
        """Update the downloader after a site changed, at most twice a day. Returns whether it is newer now."""
        with self.refresh_lock:
            if self.refreshed and time.monotonic() - self.refreshed < 12 * 3600:
                return False
            self.refreshed = time.monotonic()
            try:
                before = core.downloader_version()
                self.downloader = core.update_downloader()
                logging.info("Downloader %s, was %s", self.downloader, before)
                return self.downloader != before
            except Exception:
                logging.exception("The downloader could not be updated")
                return False

    def _find(self, item_id):
        return next((i for i in self.items if i["id"] == item_id), None)

    def on_update(self, item_id, update):
        it = self._find(item_id)
        if not it:
            return
        status = update.get("status")
        if status:
            it.pop("wait", None)
        if status == "error" and "score" in it:  # "Summarize again" failed: keep the earlier summary
            self.card.show_toast(update["error"])
            update = {"status": "done"}
            it.pop("fresh", None)
        it.update(update)
        video = update.get("video", "")
        twin = self._twin(video, it) if it["status"] == "new" else None
        if twin:
            twin.setdefault("also", []).append(it["url"])
            self.items.remove(it)
            core.thumb_path(item_id).unlink(missing_ok=True)
        if status in ("done", "error"):
            self._finished()
        self.changed()

    def changed(self):
        self.items.sort(key=lambda i: -i["at"])  # the last reel of a chat comes first
        n = sum(i["status"] == "new" for i in self.items)
        self.tray.setToolTip(f"ReelSense: {plural(n, 'new reel')}")
        core.save_json("items.json", self.items)
        self.tab.set_state(n, any(i["status"] in BUSY for i in self.items))
        self.card.render_list()
        self._refresh_buttons()

    def _finished(self):
        """When the last reel of a batch is ready, show the results or send a notification."""
        if any(i["status"] in BUSY for i in self.items):
            return
        self.batch = 0
        fresh = [i for i in self.items if i.pop("fresh", False)]
        ready = [i for i in fresh if i["status"] == "done"]
        if not fresh:
            return
        if ready and (not self.open or self.card.tab == "new"):
            self.card.set_tab("done")
        if self.open:
            return
        good = sorted((i for i in ready if i["score"] >= 7), key=lambda i: -i["score"])
        if good:
            self.tray.showMessage(f"{len(good)} of {len(ready)} worth watching", good[0]["title"])
        elif ready:
            self.tray.showMessage("Nothing you need to watch",
                                  "The summaries are ready if you want a quick look.")
        else:
            self.tray.showMessage("Could not summarize your reels", fresh[0].get("error", "")[:200])

    # ----- actions -----
    def has_key(self):
        return bool(self.settings["keys"])

    def start_selected(self):
        self.start([i for i in self.items if i["picked"] and i["status"] in WAITING])

    def start(self, chosen):
        if not self.has_key():
            self.card.show_keys()
            return
        for it in chosen:
            if it["status"] not in BUSY:
                it.update(status="queued", picked=False, fresh=True)
                self.batch += 1
                self._run(self.worker, it["id"], self._process, it["url"], dict(self.settings), self.run,
                          lambda it=it: it["title"], lambda it=it: it.get("seconds") or 0)
        self.changed()

    def stop_batch(self):
        self.run += 1
        self.batch = 0
        for it in self.items:
            if it["status"] in BUSY:
                it["status"] = "done" if "score" in it else "new"
                it.pop("wait", None)
            it.pop("fresh", None)
        self.changed()
        self.card.show_toast("Stopped")

    def open_reel(self, it):
        webbrowser.open(it["url"])
        if it["status"] == "done":
            it["opened"] = True
            self.changed()

    def copy(self, text, said):
        self.own_copy = text  # not a link the user found somewhere
        QGuiApplication.clipboard().setText(text)
        self.card.show_toast(said)

    def rate(self, it, value):
        """Thumbs up or down; the last few are given to the AI as examples of the user's taste."""
        it["like"] = None if it.get("like") is value else value
        ratings = [r for r in self.settings["ratings"] if r["id"] != it["id"]]
        if it["like"] is not None:
            # the title is often just hashtags, so say what happens in it
            what = " ".join(f"{it.get('category', '')}: {it.get('summary') or it['title']}".split())[:140]
            ratings.append({"id": it["id"], "what": what, "like": value})
        self.save(ratings=ratings[-40:])
        self.changed()

    def _drop(self, gone, text):
        self.forget_removed()
        ids = {i["id"] for i in gone}
        self.removed = [(n, i) for n, i in enumerate(self.items) if i["id"] in ids]
        self.items = [i for i in self.items if i["id"] not in ids]
        self.changed()
        self.card.show_undo(text)

    def undo(self):
        for at, it in self.removed:
            self.items.insert(at, it)
        self.removed = []
        self.changed()

    def forget_removed(self):
        for _, it in self.removed:
            core.thumb_path(it["id"]).unlink(missing_ok=True)
        self.removed = []

    def remove(self, item_id):
        self._drop([i for i in self.items if i["id"] == item_id], "Reel removed")

    def clear(self, items):
        self._drop(items, f"{plural(len(items), 'reel')} cleared")

    # ----- edge tab -----
    def open_card(self):
        self.open = True
        self.tab.snap()
        self.follow()

    def open_settings(self):
        self.card.show_settings()
        self.open_card()

    def close_card(self):
        self.open = False
        self.card.vanish()

    def _area(self):
        """Usable part of the screen the active window is on, and whether it is full screen."""
        fg, r = chat_reader.user32.GetForegroundWindow(), wt.RECT()
        screen = QGuiApplication.primaryScreen()
        full = False
        if fg and chat_reader.window_pid(fg) != chat_reader.kernel32.GetCurrentProcessId() \
                and chat_reader.user32.GetWindowRect(wt.HWND(fg), ctypes.byref(r)):
            cx, cy = (r.left + r.right) / 2, (r.top + r.bottom) / 2
            for s in QGuiApplication.screens():
                g, k = s.geometry(), s.devicePixelRatio()
                right, bottom = g.x() + g.width() * k, g.y() + g.height() * k
                if g.x() <= cx < right and g.y() <= cy < bottom:
                    screen = s
                    name = ctypes.create_unicode_buffer(64)
                    chat_reader.user32.GetClassNameW(wt.HWND(fg), name, 64)
                    full = (r.left <= g.x() and r.top <= g.y() and r.right >= right - 1
                            and r.bottom >= bottom - 1 and s.availableGeometry() != g
                            and name.value not in ("Progman", "WorkerW"))
            self.screen_name = screen.name()
        else:  # our own window is active: stay on the screen we were on
            screen = next((s for s in QGuiApplication.screens() if s.name() == self.screen_name), screen)
        return screen.availableGeometry(), full

    def follow(self):
        """Keep the tab and card on the screen in use. Runs a few times a second."""
        if self.open_event and kernel32.WaitForSingleObject(self.open_event, 0) == 0:
            self.open_card()  # ReelSense was started again, for example from the Start menu
            return
        if self.quit_event and kernel32.WaitForSingleObject(self.quit_event, 0) == 0:
            self.quit()
            return
        if self.tab.dragging:
            return
        self.area, self.full = area, _ = self._area()
        y = area.top() + min(max(self.settings.get("tab_y", 250), 0), area.height() - EdgeTab.H)
        self.spot = QRect(area.right() + 1 - EdgeTab.W, y, EdgeTab.W, EdgeTab.H)
        if self.tab.pos() != self.spot.topLeft():
            self.tab.move(self.spot.topLeft())
        if self.open:
            w, h = CARD_W + 2 * SHADOW, min(area.height(), 800)
            top = min(max(y - 170, area.top()), area.bottom() + 1 - h)
            self.card.place(QRect(area.right() + 1 - w + 4, top, w, h), self.spot)

    def track(self, cursor=None):
        """Show the tab only while the pointer is at the very edge, or on the tab once it is out."""
        if self.tab.dragging:
            return
        cursor, now = cursor or QCursor.pos(), time.monotonic()
        if cursor != self.pointed:
            self.pointed, self.pointed_at = cursor, now
        pressed = chat_reader.user32.GetAsyncKeyState(1) & 0x8000  # e.g. dragging a scroll bar
        # Peek: the closer the pointer is to the tab, the more of it shows (up to 5 px).
        dx = self.area.right() - cursor.x()
        dy = max(self.spot.top() - cursor.y(), cursor.y() - self.spot.bottom(), 0)
        near = 1 - math.hypot(dx, dy) / 130
        # far from the edge, or with a pointer that rests, there is nothing to animate: look less often to save power
        every = 16 if self.tab.out or dx < 500 and now - self.pointed_at < 2 else 80
        if self.pointer.interval() != every:
            self.pointer.setInterval(every)
        if near <= 0 or dx < -1 or self.open or self.full or (pressed and not self.tab.out):
            self.near_since, rest = None, 0.0
        else:
            self.near_since = self.near_since or now
            rest = 5 * near / EdgeTab.W if now - self.near_since >= 0.1 else 0.0

        if self.open or self.full or not self.spot.contains(cursor):
            self.edge_since = None
            self.tab.reveal(False, rest)
        elif not self.tab.wanted:
            if dx > 1 or pressed:
                self.edge_since = None
            elif self.edge_since is None:
                self.edge_since = now
            elif now - self.edge_since >= 0.12:  # resting on the very edge, not just passing
                self.tab.reveal(True)
        self.tab.peek(rest)

    def _tab_dropped(self, y):
        area, _ = self._area()
        self.save(tab_y=min(max(y - area.top(), 0), area.height() - EdgeTab.H))

    def quit(self):
        self.run += 1  # tells running work to stop
        self.closing.set()
        self.watcher.stop.set()
        self.forget_removed()
        core.save_json("items.json", self.items)
        self.previews.shutdown(wait=False, cancel_futures=True)
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.tray.hide()
        QApplication.quit()


OPEN_EVENT, QUIT_EVENT = f"{core.NAME}-open", f"{core.NAME}-quit"
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateEventW.restype = kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.SetEvent.argtypes = [wt.HANDLE]


def start_log():
    core.DATA.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(core.DATA / "log.txt", maxBytes=200_000, backupCount=1,
                                                   encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("comtypes").setLevel(logging.WARNING)
    sys.excepthook = lambda *e: logging.error("Unexpected problem", exc_info=e)
    threading.excepthook = lambda a: logging.error("Unexpected problem", exc_info=(a.exc_type, a.exc_value,
                                                                                   a.exc_traceback))


def main():
    if "--check" in sys.argv:  # the setup asks whether everything loads
        core.downloader_version()
        chat_reader.Scanner()
        return
    # set by ReelSense.exe for itself only
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE"):
        os.environ.pop(name, None)
    main.mutex = kernel32.CreateMutexW(None, False, f"{core.NAME}-single-instance")
    running = ctypes.get_last_error() == 183
    if running or "--quit" in sys.argv:
        if running:  # ask the running copy to open its card (or to quit), then leave
            name = QUIT_EVENT if "--quit" in sys.argv else OPEN_EVENT
            kernel32.SetEvent(kernel32.CreateEventW(None, False, False, name))
        return
    core.adopt_old_data()
    start_log()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReelSense.App")
    qt = QApplication(sys.argv)
    qt.setApplicationName("ReelSense")
    qt.setWindowIcon(QIcon(logo_pixmap(64)))
    qt.setQuitOnLastWindowClosed(False)
    app = App()
    logging.info("ReelSense %s started", core.VERSION)
    if not app.has_key() and not app.settings.get("welcomed"):
        app.card.show_welcome()
        app.open_card()
    elif "--open" in sys.argv:
        app.open_card()
    qt.exec()
    core.clear_temp()
    logging.info("ReelSense closed")
    logging.shutdown()
    os._exit(0)  # otherwise a running download would keep a hidden copy open, which blocks the next start


if __name__ == "__main__":
    main()
