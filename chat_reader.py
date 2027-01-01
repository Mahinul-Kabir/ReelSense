"""Finds video links in the chat window the user is currently in.

Uses Windows UI Automation (the accessibility interface screen readers use). It only looks at known
chat apps and chat websites, only returns video links with their sender and time, and never clicks or types.
"""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import logging
import re
import threading
import time
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

from comtypes import COMError

import core
from core import Shared

BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}
APPS = {"whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp", "telegram.exe": "Telegram",
        "messenger.exe": "Messenger", "discord.exe": "Discord", "slack.exe": "Slack",
        "signal.exe": "Signal", "viber.exe": "Viber", "ms-teams.exe": "Teams",
        "instagram.exe": "Instagram"}
FB_POPUP = "Messenger pop-up"  # small chat windows on other Facebook pages
MAX_LINKS = 30  # newest links per scan

NAME, VALUE, CONTROL_TYPE, ELEMENT_ID, CLASS, BOX = 30005, 30045, 30003, 30011, 30012, 30001
LINK, DOCUMENT, EDIT, TEXT, BUTTON = 50005, 50030, 50004, 50020, 50000
GROUP, GRID, ROW, LIST_ITEM, IMAGE = 50026, 50028, 50029, 50007, 50006
BUTTON_SIZE, BUTTON_GAP = 32, 8
DESCENDANTS = 4

user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
user32.GetForegroundWindow.restype = user32.WindowFromPoint.restype = user32.GetAncestor.restype = wt.HWND
user32.WindowFromPoint.argtypes, user32.GetAncestor.argtypes = [wt.POINT], [wt.HWND, wt.UINT]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                                ctypes.POINTER(wt.DWORD)]


def window_pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def exe_name(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return PureWindowsPath(buf.value).name.lower() if ok else ""
    finally:
        kernel32.CloseHandle(h)


def chat_site(url):
    """Name of the chat website at this address, or None if it is not a chat page."""
    try:
        u = urlsplit(url)
        host = (u.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    if host == "messenger.com" or ((host == "facebook.com" or host.endswith(".facebook.com"))
                                   and u.path.startswith("/messages")):
        return "Messenger"
    if host == "discord.com" and u.path.startswith("/channels"):
        return "Discord"
    if host == "facebook.com" or host.endswith(".facebook.com"):
        return FB_POPUP
    if host == "instagram.com" and u.path.startswith("/direct"):
        return "Instagram"
    if host == "threads.com" and re.match(r"/(?:messages|direct)\b", u.path):
        return "Threads"
    return {"web.whatsapp.com": "WhatsApp", "web.telegram.org": "Telegram",
            "app.slack.com": "Slack", "teams.microsoft.com": "Teams",
            "teams.live.com": "Teams"}.get(host)


# ---------- days and times as chat apps write them ----------
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _month_first():
    buf = ctypes.create_unicode_buffer(80)
    kernel32.GetLocaleInfoEx(None, 0x1F, buf, 80)  # the short date format of this PC
    return buf.value.lower().lstrip("d,. ").startswith("m") and not buf.value.startswith("d")


def read_day(text, today=None):
    """The date meant by "Today", "Monday", "12/20/2026" or "December 20, 2026"; None if it is not a day."""
    text, today = " ".join(text.split()).strip().lower(), today or dt.date.today()
    if text in ("today", "yesterday"):
        return today - dt.timedelta(text == "yesterday")
    if text in WEEKDAYS:
        return today - dt.timedelta((today.weekday() - WEEKDAYS.index(text) - 1) % 7 + 1)
    m = re.fullmatch(r"(\d{1,4})[/.-](\d{1,2})[/.-](\d{1,4})", text)
    if m:
        a, b, c = map(int, m.groups())
        if a > 31:
            orders = [(a, b, c)]
        else:
            year = c + 2000 if c < 100 else c
            orders = [(year, a, b), (year, b, a)] if _month_first() else [(year, b, a), (year, a, b)]
        for order in orders:
            try:
                day = dt.date(*order)
            except ValueError:
                continue
            if day <= today:
                return day
        return None
    if re.search(r"[a-z]{3}", text) and re.search(r"\d", text) and len(text) < 40:
        text = re.sub(r"^(?:%s),? " % "|".join(WEEKDAYS), "", text)
        for form in ("%B %d, %Y", "%d %B %Y", "%b %d, %Y", "%d %b %Y"):
            try:
                return dt.datetime.strptime(text, form).date()
            except ValueError:
                pass
    return None


def read_clock(text):
    """(hour, minute) of a text that starts with a time such as "9:05 PM" or "21:05"; otherwise None."""
    m = re.match(r"\s*(\d{1,2})[:.](\d{2})(?:\s*([ap])\.?\s?m\b)?", text, re.I)
    if not m:
        return None
    hour, minute = int(m[1]), int(m[2])
    if m[3]:
        hour = hour % 12 + 12 * (m[3].lower() == "p")
    return (hour, minute) if hour < 24 and minute < 60 else None


def moment(clock, day):
    """(seconds since 1970, whether the day is certain) for a time on a day; the day may be None."""
    if not clock:
        return 0, True
    now = dt.datetime.now()
    at = dt.datetime.combine(day or now.date(), dt.time(*clock))
    if not day and at > now + dt.timedelta(minutes=2):
        at -= dt.timedelta(1)
    return at.timestamp(), bool(day)


def read_moment(text):
    """moment() of a text such as "Wednesday 3:07am", "3:07am" or "December 20, 2026, 3:07 PM"."""
    m = re.fullmatch(r"(.*?)[\s,]*(?:\bat\s+)?(\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s?m\.?)?)", " ".join(text.split()), re.I)
    if not m:
        return 0, True
    day, today = None, dt.date.today()
    if m[1]:
        day = read_day(m[1]) or read_day(f"{m[1]}, {today.year}")
        if day and day > today:  # "December 30" without a year, read in January
            day = read_day(f"{m[1]}, {today.year - 1}")
        if not day:  # better no time than a wrong one
            return 0, True
    return moment(read_clock(m[2]), day)


# How Messenger describes a message: "At Wednesday 3:07am, Alex: the message"
_LABEL = re.compile(r"At (.{0,40}?\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s?m\.?)?), (.{1,80}?): ", re.I)


def newest_last(shared, most=MAX_LINKS):
    """One entry per link, in the order of the chat; a link sent twice counts where it was sent last, except
    that sending a friend's reel back does not make it the user's own."""
    out = {}
    for s in shared:
        if s.sender == "You" and out.get(s.url, s).sender not in ("You", ""):
            continue
        out.pop(s.url, None)
        out[s.url] = s
    return list(out.values())[-most:] if most else list(out.values())


class Scanner:
    """Create and use on a single thread."""

    def __init__(self, site_check=chat_site):
        import comtypes.client
        comtypes.CoInitialize()
        # The description of Windows' reading functions comes with the app. Windows updates can change it: then a
        # new one is made in memory, as the program folder cannot be written to.
        comtypes.client.gen_dir = None
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.point = U.tagPOINT
        self.uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=U.IUIAutomation)
        self.cache = self._request(NAME, VALUE, CONTROL_TYPE)
        self.full = self._request(NAME, VALUE, CONTROL_TYPE, ELEMENT_ID, CLASS)
        self.full.TreeFilter = self.uia.RawViewCondition  # some times are only in the detailed view
        self.site_check, self.last = site_check, {}
        self.boxes = self._request(BOX)
        self.boxes.TreeFilter = self.uia.RawViewCondition
        self.frames = self._request(NAME, CONTROL_TYPE, ELEMENT_ID, BOX)
        self.beside = {}  # address -> (where its message was, where the button went)
        self.found, self.anchors, self.mine, self.group = set(), [], set(), False  # see scan, places and _telegram
        self.spots, self.aside, self.frame = [], None, None  # link elements of the last scan, see places()
        cond = self.uia.CreatePropertyCondition
        self.all = self.uia.CreateTrueCondition()
        self.is_doc = cond(CONTROL_TYPE, DOCUMENT)
        self.is_grid = cond(CONTROL_TYPE, GRID)
        self.is_link = cond(CONTROL_TYPE, LINK)
        self.is_shown = self.uia.CreateOrCondition(
            self.uia.CreateOrCondition(cond(CONTROL_TYPE, TEXT), cond(CONTROL_TYPE, BUTTON)),
            self.uia.CreateOrCondition(cond(CONTROL_TYPE, LINK), cond(CONTROL_TYPE, IMAGE)))
        self.is_telegram_chat = self.uia.CreateOrCondition(cond(CLASS, "class HistoryView::ListWidget"),
                                                           cond(CLASS, "class HistoryInner"))
        # Desktop apps expose links in many element types, so look at everything except text boxes:
        # what the user is typing is never read.
        self.not_edit = self.uia.CreateNotCondition(cond(CONTROL_TYPE, EDIT))

    def _request(self, *properties):
        request = self.uia.CreateCacheRequest()
        for p in properties:
            request.AddProperty(p)
        return request

    def _find(self, el, condition):
        found = el.FindAllBuildCache(DESCENDANTS, condition, self.cache)
        for i in range(found.Length):
            try:
                e = found.GetElement(i)
                value, name = str(e.GetCachedPropertyValue(VALUE) or ""), str(e.GetCachedPropertyValue(NAME) or "")
            except COMError:  # it went away while the chat was scrolling
                continue
            yield e, value, name

    def _wake(self, hwnd):
        """Chrome, and apps built on it, only describe their page once somebody asks what is at a point inside
        it. This only asks; nothing is clicked."""
        r = wt.RECT()
        if user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r)):
            self.uia.ElementFromPoint(self.point((r.left + r.right) // 2, (r.top + r.bottom) // 2))
            time.sleep(0.3)

    def _first_page(self, root, hwnd):
        page = root.FindFirst(DESCENDANTS, self.is_doc)
        if not page:
            self._wake(hwnd)
            page = root.FindFirst(DESCENDANTS, self.is_doc)
        return page

    def scan(self, hwnd):
        """Return (chat name, list of Shared, oldest first), or None when this is not a chat window.
        self.found has the addresses of all links, also of the oldest ones that are left out."""
        hit = self._read(hwnd)
        self.found = {s.url for s in hit[1]} if hit else set()
        return hit and (hit[0], hit[1][-MAX_LINKS:])

    def _read(self, hwnd):
        exe = exe_name(window_pid(hwnd))
        self.spots, self.aside, self.frame = [], None, None
        if exe in APPS:
            name, root = APPS[exe], self.uia.ElementFromHandle(hwnd)
            if name == "Telegram":
                return name, self._telegram(root)
            # Most chat apps are web pages in a window. Reading only the first page matters: WhatsApp
            # reports the same page about a hundred times, which takes seconds.
            page = self._first_page(root, hwnd)
            return name, self._page(page, name, self.not_edit) if page else self._links(root, self.not_edit)
        if exe in BROWSERS:
            root = self.uia.ElementFromHandle(hwnd)
            if not self._first_page(root, hwnd):
                return None
            for doc, url, _ in self._find(root, self.is_doc):
                name = self.site_check(url)
                if name == FB_POPUP:
                    # only links inside an open pop-up chat, never the news feed
                    links, open_chat = [], False
                    for el, _, title in self._find(doc, self.not_edit):
                        if title.lower().startswith("messages in conversation"):
                            open_chat = True
                            links += self._links(el, self.is_link)
                    return ("Messenger", newest_last(links, None)) if open_chat else None
                if name:
                    return name, self._page(doc, name, self.is_link)
        return None

    def _page(self, page, name, condition):
        if name not in ("WhatsApp", "Discord", "Messenger"):
            return self._links(page, condition)
        # A full reading takes long, so first look at the links alone: mostly nothing has changed.
        links, self.frame = [], page
        if name == "WhatsApp":
            self.aside = page.FindFirst(DESCENDANTS, self.is_grid)  # the list of chats
        for e, value, text in self._find(page, self.is_link):
            links.append(value)
            self._spot(e, value, text)
        before, found, when = self.last.get(name, (None, [], 0))
        if links != before or time.monotonic() - when > 30:
            found = {"WhatsApp": self._whatsapp, "Discord": self._discord, "Messenger": self._messenger}[name](page)
            if found is None:
                found = self._links(page, condition)
            self.last[name] = (links, found, time.monotonic())
        return found

    def _links(self, root, condition):
        """Links only, for apps that do not say who sent them."""
        out, self.spots, self.frame = [], [], root
        for e, value, name in self._find(root, condition):
            self._spot(e, value, name)
            out += [Shared(link) for text in (value, name) for link in core.extract_links(text)]
        return newest_last(out, None)

    # ----- where the links are on the screen -----
    def _spot(self, e, *texts):
        link = next((x for text in texts for x in core.extract_links(text)), None)
        if link:
            self.spots.append((link, e))

    @staticmethod
    def _box(e):
        r = e.CurrentBoundingRectangle
        return r.left, r.top, r.right, r.bottom

    def moved(self, hwnd, before):
        """A quick look at a few links, to notice scrolling. Compare the result with the one before."""
        r = wt.RECT()
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
        now = [(r.left, r.top, r.right, r.bottom)]
        links = [e for _, e in self.spots]
        for e in self.anchors[:2] or links[-1:] + links[len(links) // 2:][:1]:
            now.append(self._box(e))
        return now, before is not None and now != before

    def places(self, hwnd, urls):
        """([(url, box of the button, whether its words open to the left)], box of the chat) for the links in urls
        whose message can be seen now. A button sits just outside the message, level with its top, on the side
        where the chat is empty, and stays in view as long as the message does."""
        self.anchors = []
        if not self.spots:
            return [], (0, 0, 0, 0)
        r = wt.RECT()
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
        window, f = (r.left, r.top, r.right, r.bottom), self._box(self.frame)
        area = max(f[0], r.left), max(f[1], r.top), min(f[2], r.right), min(f[3], r.bottom)
        aside = self._box(self.aside) if self.aside else None
        scale = user32.GetDpiForWindow(wt.HWND(hwnd)) / 96 or 1
        cards = {}
        for url, e in self.spots:
            try:
                box = self._box(e)
                x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
                if url not in urls or box[2] - box[0] < 8 or box[3] < area[1] - 2500 or box[1] > area[3] + 1000 \
                        or not area[0] <= x <= area[2] \
                        or (aside and aside[0] <= x <= aside[2] and aside[1] <= y <= aside[3]):
                    continue
                chain, at = self._around(e)
                message, _, _, whole = chain[at] if at is not None else (None, 0, "", box)
                if whole[3] < area[1] or whole[1] > area[3]:
                    continue
                view = self._view(chain[at + 1:], area) if message else area
                card = box if not message else self._card(chain[:at], whole) if at else \
                    self._telegram_card(url, whole, scale)
            except Exception:  # the message is gone
                continue
            seen = min(card[3], view[3]) - max(card[1], view[1])
            # one button for an address and its preview, which may write the address of the same reel differently
            key = url if "story_fbid=" in url else re.split("[/=]", url.rstrip("/"))[-1], whole
            if key not in cards:
                cards[key] = seen, card, message, e, view, url
            elif seen > cards[key][0]:
                cards[key] = seen, card, message, e, view, cards[key][5]
        out = []
        for (_, whole), (seen, card, message, e, view, url) in cards.items():
            size = round(BUTTON_SIZE * scale)
            if seen < min(size, (card[3] - card[1]) * 0.8):
                continue
            try:
                if self._uncovered(hwnd, card, whole, view, window):
                    out.append((url, *self._beside(url, card, whole, message, view, area, scale)))
                    self.anchors.append(e)
            except Exception:
                continue
        return out, area

    def _around(self, e):
        """The elements around e from the inside out, as (element, type, id, box), up to the page or window, and
        the position of the message among them (None if there is none)."""
        chain, at = [], None
        e = e.BuildUpdatedCache(self.frames)
        while e and len(chain) < 90:
            kind, name = e.CachedControlType, e.CachedAutomationId or ""
            r = e.CachedBoundingRectangle
            if at is not None and kind == DOCUMENT:
                break
            chain.append((e, kind, name, (r.left, r.top, r.right, r.bottom)))
            if at is None and (kind == ROW or kind == LIST_ITEM and (len(chain) == 1 or name.startswith("chat-messages-"))
                               or kind == GROUP and _LABEL.match((e.CachedName or "") + " ")):
                at = len(chain) - 1  # a list item right away is Telegram, where the link is the message itself
            if at is None and len(chain) > 40:
                break
            e = self.uia.RawViewWalker.GetParentElementBuildCache(e, self.frames)
        return chain, at

    @staticmethod
    def _view(chain, area):
        """The part of the area in which the message scrolls. chain: what is around it."""
        top, bottom = area[1], area[3]
        for _, _, _, b in chain:
            if b[3] - b[1] >= 120:  # some frames have no height of their own
                top, bottom = max(top, b[1]), min(bottom, b[3])
        return area[0], top, area[2], bottom

    @staticmethod
    def _card(chain, whole):
        """The box of the bubble or preview around a link: the largest part that is not as wide as the chat.
        chain: from the link to just inside the message."""
        card = chain[0][3]
        for _, _, name, b in chain[1:]:
            if b[2] - b[0] > 0.9 * (whole[2] - whole[0]) or name.startswith("message-"):
                break  # the second is Discord's frame around everything below the text
            if b[2] - b[0] >= card[2] - card[0] and b[3] - b[1] >= card[3] - card[1]:
                card = b
        return card

    def _telegram_card(self, url, whole, scale):
        """Telegram only tells the full width of the chat, but its bubbles are at most 430 wide. A day may be
        written above the bubble."""
        left, top, right, bottom = whole
        wide = right - left >= 880 * scale  # then all messages are on the left, with a picture of the sender
        pad, width = (16 + 48 * (wide or self.group)) * scale, 430 * scale
        if url in self.mine and not wide:
            left, right = max(left, right - 16 * scale - width), right - 16 * scale
        else:
            left, right = left + pad, min(left + pad + width, right)
        top = top + 52 * scale if bottom - top > 140 * scale else max(top, bottom - 44 * scale)
        return round(left), round(top), round(right), round(bottom - 6 * scale)

    def _beside(self, url, card, whole, message, view, area, scale):
        """(box of the button, whether its words open to the left)"""
        size, gap = round(BUTTON_SIZE * scale), round(BUTTON_GAP * scale)
        top, bottom = max(card[1], view[1]), min(card[3], view[3])
        before = self.beside.get(url)
        if before and before[0] == (card, whole, top, bottom):
            return before[1]
        limits = whole if message else area
        own = message is not None and limits[2] - card[2] < card[0] - limits[0] \
            and not (message.CachedAutomationId or "").startswith("chat-messages-")  # Discord: all on the left
        if card[3] - card[1] < 2 * size:  # a single line: level with its middle
            first = min(max((card[1] + card[3] - size) // 2, view[1] + 2), view[3] - size - 2)
            rows = [first]
        else:
            rows = [y for y in range(min(top + 2, bottom - size), bottom - size + 1, size + 6)][:4]
        # what sticks out of the bubble on that side, except lines of text that merely have room for the full width
        taken = [b for b in (self._things_in(message) if message else ())
                 if (b[0] < card[0] - 2 if own else b[2] > card[2] + 2) and b[2] - b[0] < 0.8 * (whole[2] - whole[0])]
        spot = None
        for y in rows:
            for step in range(0, 3 * size, 6):
                x = card[0] - gap - size - step if own else card[2] + gap + step
                if x < limits[0] or x + size > limits[2]:
                    break
                if not any(a < x + size + 2 and b > x - 2 and c < y + size and d > y for a, c, b, d in taken):
                    spot = x, y
                    break
            if spot:
                break
        # no room beside it: in its corner
        x, y = spot or (card[0] + 6 if own else card[2] - size - 6, rows[0])
        result = (x, y, x + size, y + size), own or x + 200 * scale > area[2]
        if len(self.beside) > 200:
            self.beside.clear()
        self.beside[url] = (card, whole, top, bottom), result
        return result

    def _things_in(self, message):
        """The boxes of texts, buttons and pictures in a message."""
        found, out = message.FindAllBuildCache(DESCENDANTS, self.is_shown, self.boxes), []
        for i in range(found.Length):
            try:
                r = found.GetElement(i).CachedBoundingRectangle
            except COMError:
                continue
            if r.right - r.left > 3 and r.bottom - r.top > 3:
                out.append((r.left, r.top, r.right, r.bottom))
        return out

    def _uncovered(self, hwnd, card, whole, view, window):
        """Whether the message itself can be seen, not a picture viewer, menu or other window above it."""
        left, top, right, bottom = card[0], max(card[1], view[1]), card[2], min(card[3], view[3])
        for x, y in (((left + right) // 2, (top + bottom) // 2), (left + 14, top + 10), (right - 14, bottom - 10)):
            front = user32.WindowFromPoint(wt.POINT(x, y))
            if user32.GetAncestor(front, 2) != hwnd:
                if window_pid(front) == kernel32.GetCurrentProcessId():
                    return True  # our own summary lies there
                continue
            a = self._box(self.uia.ElementFromPoint(self.point(x, y)))
            if a[0] >= whole[0] - 6 and a[1] >= whole[1] - 6 and a[2] <= whole[2] + 6 and a[3] <= whole[3] + 6:
                return True
            if a[0] < window[0] - 2 or a[1] < window[1] - 2 or a[2] > window[2] + 2 or a[3] > window[3] + 2:
                return True  # not something in front: WhatsApp keeps an invisible panel over half of the chat
            if a[0] <= left and a[2] >= right and a[1] <= top and a[3] >= bottom and \
                    (a[2] - a[0]) * (a[3] - a[1]) < 0.8 * (window[2] - window[0]) * (window[3] - window[1]):
                return True  # the space around the message
        return False

    def _elements(self, root):
        """(element, control type, name) of everything below root, in reading order."""
        found = root.FindAllBuildCache(DESCENDANTS, self.all, self.full)
        for i in range(found.Length):
            try:
                e = found.GetElement(i)
                kind, name = e.CachedControlType, str(e.CachedName or "")
            except COMError:  # it went away while the chat was scrolling
                continue
            yield e, kind, name

    @staticmethod
    def _targets(e, name):
        return core.extract_links(str(e.GetCachedPropertyValue(VALUE) or "")) or core.extract_links(name)

    def _whatsapp(self, page):
        # The chat list comes first. Skip it: its previews belong to other chats.
        grid, skip = page.FindFirstBuildCache(DESCENDANTS, self.is_grid, self.full), 0
        elements = list(self._elements(page))
        if grid:
            at = next((n for n, (_, kind, _) in enumerate(elements) if kind == GRID), 0)
            skip = at + 1 + grid.FindAllBuildCache(DESCENDANTS, self.all, self.full).Length
        out, waiting, sender, day = [], [], "", None

        def finish(clock=None):
            out.extend(Shared(link, sender, *moment(clock, day)) for link in waiting)
            waiting.clear()
        for e, kind, name in elements[skip:]:
            if kind == ROW:
                finish()
            elif kind == GROUP and name.endswith(":") and len(name) < 80:
                sender = name[:-1].strip()
            elif kind == LINK:
                waiting += [x for x in self._targets(e, name) if x not in waiting]
            elif kind in (TEXT, BUTTON) and name:
                clock = read_clock(name.removeprefix("Edited"))
                if clock and waiting and len(name) < 40:
                    finish(clock)  # the time stands at the end of its message
                elif kind == TEXT and len(name) < 40 and read_day(name) and not self._in_message(e):
                    day = read_day(name)
        finish()
        return newest_last(out, None)

    def _in_message(self, e):
        """Tells a message that just says "Today" from a day heading."""
        walker = self.uia.RawViewWalker
        for _ in range(12):
            e = walker.GetParentElement(e)
            if not e:
                return False
            if e.CurrentControlType == ROW:
                return True
            if e.CurrentControlType == DOCUMENT:
                return False
        return False

    def _discord(self, page):
        """None if this page has no message list."""
        out, any_message, inside = [], False, False
        sender, name_above, sent, me = "", "", 0, None  # me: the user's own name, shown below the list of chats
        for e, kind, name in self._elements(page):
            tag = e.CachedAutomationId or ""
            m = re.fullmatch(r"chat-messages-\d+-(\d+)", tag)
            if m:  # the number of a message holds the moment it was sent
                any_message = inside = True
                name_above, sent = "", ((int(m[1]) >> 22) + 1420070400000) / 1000
            elif me is None and kind == BUTTON and (e.CachedClassName or "").startswith("accountPopoutButton"):
                me = ""
            elif me == "" and kind == TEXT and name.strip():
                me = name.strip()
            elif kind == EDIT:
                inside = False  # the text box comes after the last message
            elif inside and tag.startswith("message-timestamp-"):
                sender = name_above or sender  # without a name, it is the same person as above
            elif inside and kind == BUTTON and (e.CachedClassName or "").startswith("username"):
                name_above = name.strip()
            elif inside and kind == LINK:
                out += [Shared(link, "You" if me and sender == me else sender, sent) for link in self._targets(e, name)]
        return newest_last(out, None) if any_message else None

    def _messenger(self, page):
        """None if this page has no message list, or is in another language."""
        out, inside, sender, sent, sure = [], False, "", 0, True
        for e, kind, name in self._elements(page):
            if name.lower().startswith("messages in conversation"):
                inside = True  # the list of chats before it shows links of other chats
            elif not inside:
                continue
            elif kind == EDIT:
                break
            elif kind == GROUP and (m := _LABEL.match(name + " ")):
                sender, (sent, sure) = m[2].strip(), read_moment(m[1])
            elif kind == GROUP and name.startswith("At "):  # a message whose label cannot be read
                sender, sent, sure = "", 0, True
            elif kind == LINK:
                out += [Shared(link, sender, sent, sure) for link in self._targets(e, name)]
        return newest_last(out, None) if inside else None

    def _telegram(self, root):
        chat = root.FindFirst(DESCENDANTS, self.is_telegram_chat)
        if not chat:
            return []
        out, links, fields, self.frame, senders = [], [], {}, chat, set()

        def finish():
            text = fields.get("time", "")
            day, at, clock = text.rpartition("at ")
            sent, sure = moment(read_clock(clock), read_day(day.strip() or "today") if at else None)
            sender = fields.get("sender", "").strip()
            out.extend(Shared(link, "You" if sender == "Me" else sender, sent, sure) for link in links)
            (self.mine.update if sender == "Me" else self.mine.difference_update)(links)
            senders.add(sender)
            links.clear()
            fields.clear()
        for e, kind, name in self._elements(chat):
            if kind == LIST_ITEM:
                finish()
                links += core.extract_links(name)
                self._spot(e, name)
            elif kind == ROW:
                value = str(e.GetCachedPropertyValue(VALUE) or "")
                if name.lower() in ("sender", "time"):
                    fields[name.lower()] = value
                links += [x for x in core.extract_links(value) if x not in links]
        finish()
        self.group = len(senders - {"Me", ""}) > 1
        return newest_last(out, None)


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wt.UINT), ("tick", wt.DWORD)]


def last_input():
    """When a key or the mouse was last used, as a number that only changes with every use."""
    info = _LastInput(ctypes.sizeof(_LastInput))
    user32.GetLastInputInfo(ctypes.byref(info))
    return info.tick


def title(hwnd):
    text = ctypes.create_unicode_buffer(200)
    user32.GetWindowTextW(wt.HWND(hwnd), text, 200)
    return text.value


class ChatWatcher(threading.Thread):
    """Calls on_chat(hwnd, name, links) while a chat is in front, on_chat(0, "", []) otherwise, and
    on_places(places, area) whenever the links move, appear or disappear (see Scanner.places)."""

    def __init__(self, on_chat, interval=1.0, on_places=None):
        super().__init__(daemon=True)
        self.on_chat, self.interval, self.on_places = on_chat, interval, on_places
        self.stop, self.paused, self.marking, self.failed = threading.Event(), False, True, set()

    def run(self):
        try:
            self.scanner = Scanner()
        except Exception:
            logging.exception("Chat reading is not available")
            return
        self.at, self.urls, self.shown, self.still = 0, set(), None, None
        self.chatting = True  # whether the window in front has a chat
        self.gliding, self.missed, due, earliest = 0, False, 0, 0
        since = again = 0  # when this window came to the front, and when to look for places again
        seen, quiet, used, used_at = None, 0, 0, 0  # the last reading, how often nothing changed, the last input
        while not self.stop.wait(0.05 if self.gliding or self.shown and self.shown[0]
                                 and time.monotonic() - used_at < 2 else 0.12):
            if used != (used := last_input()):
                used_at = time.monotonic()
            now, hwnd = time.monotonic(), user32.GetForegroundWindow()
            if hwnd and window_pid(hwnd) == kernel32.GetCurrentProcessId():  # our own card: the chat is behind it
                hwnd = self.at if user32.IsWindowVisible(wt.HWND(self.at)) and not user32.IsIconic(
                    wt.HWND(self.at)) else 0
                due = max(due, now + 0.2)
            if self.paused or not hwnd:
                self._show([])
                continue
            if hwnd != self.at:
                self._show([])
                self.at, self.still, self.urls, self.gliding = hwnd, None, set(), 0
                due, since, again, seen, quiet = now + 0.15, now, now + 0.5, None, 0
            if quiet and (title(hwnd) != seen[0] or self.chatting and used != seen[1]):
                quiet, due = 0, min(due, max(now + 0.1, earliest))  # something may have happened: look soon
            if now >= due:
                before, seen = seen, (title(hwnd), used)
                old = self.urls
                read = self._scan(hwnd)
                took = time.monotonic() - now
                # Read less often while nobody does anything in the chat, or in a window without one
                same = (read and before and before[0] == seen[0] and old == self.urls
                        and (not self.chatting or before[1] == used))
                quiet = min(quiet + 1, 2) if same else 0
                due = time.monotonic() + max(self.interval * (1 + quiet), took * 8)  # go easy on slow, busy windows
                earliest = time.monotonic() + took * 8
            elif self.urls and self.marking and self.on_places:
                if self._follow(hwnd):  # it was scrolled, so other links may be on screen now
                    due = min(due, max(now + 0.3, earliest))
                elif now >= again and now - since < 3 and not self.gliding and not (self.shown and self.shown[0]):
                    again = now + 0.3  # a window that just came to the front may not be drawn yet
                    self._look(hwnd)
            elif not self.marking:
                self._show([])

    def _scan(self, hwnd):
        try:
            hit = self.scanner.scan(hwnd)
        except Exception as e:  # window closed or busy mid-scan; try again next round
            if type(e) not in self.failed:  # worth knowing, but not every second
                self.failed.add(type(e))
                logging.info("A chat window could not be read: %r", e)
            return False
        self.urls, self.chatting = self.scanner.found, hit is not None
        self.on_chat(hwnd, *hit) if hit else self.on_chat(0, "", [])
        if self.on_places and self.marking and not self.gliding:
            self._look(hwnd)
        return True

    def _look(self, hwnd):
        try:
            places, area = self.scanner.places(hwnd, self.urls)
            still = self.scanner.moved(hwnd, None)[0]
            shown = self.shown[0] if self.shown and still == self.still else []
            gone = [p for p in shown if p[0] not in {q[0] for q in places}]
            if gone and not self.missed:  # nothing moved: look once more before a button goes, so none flickers
                self.missed = True
                return
            self.missed, self.still = False, still
            self._show(places, area)
        except Exception:
            self._show([])

    def _follow(self, hwnd):
        """Hide the buttons while the chat moves and put them back once it rests. Returns whether it just did."""
        try:
            self.still, moving = self.scanner.moved(hwnd, self.still)
        except Exception:  # the message was removed
            self.urls = set()
            self._show([])
            return True
        if moving:
            self._show([])
            self.gliding = 4  # quiet looks to wait for; smooth scrolling pauses in between
        elif self.gliding:
            self.gliding -= 1
            if not self.gliding:
                self._look(hwnd)
                return True
        return False

    def _show(self, places, area=(0, 0, 0, 0)):
        if self.on_places and (places, area) != self.shown and (places or not self.shown or self.shown[0]):
            self.shown = (places, area)
            self.on_places(places, area)
