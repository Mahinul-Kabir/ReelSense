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


def newest_last(shared):
    """One entry per link, in the order of the chat; a link sent twice counts where it was sent last, except
    that sending a friend's reel back does not make it the user's own."""
    out = {}
    for s in shared:
        if s.sender == "You" and out.get(s.url, s).sender not in ("You", ""):
            continue
        out.pop(s.url, None)
        out[s.url] = s
    return list(out.values())[-MAX_LINKS:]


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
        self.cleared = {}  # address -> (box of its link, the same with room for the button)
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
            e = found.GetElement(i)
            yield e, str(e.GetCachedPropertyValue(VALUE) or ""), str(e.GetCachedPropertyValue(NAME) or "")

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
        """Return (chat name, list of Shared, oldest first), or None when this is not a chat window."""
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
                    return ("Messenger", newest_last(links)) if open_chat else None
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
        return newest_last(out)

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
        """A quick look at two links, to notice scrolling. Compare the result with the one before."""
        r = wt.RECT()
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
        now = [(r.left, r.top, r.right, r.bottom)]
        for _, e in (self.spots[-1:] + self.spots[len(self.spots) // 2:][:1]):
            now.append(self._box(e))
        return now, before is not None and now != before

    def places(self, hwnd, urls):
        """([(url, box)], box of the chat) for the links in urls that can be seen now, one per message."""
        if not self.spots:
            return [], (0, 0, 0, 0)
        r = wt.RECT()
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
        f = self._box(self.frame)
        area = max(f[0], r.left), max(f[1], r.top), min(f[2], r.right), min(f[3], r.bottom)
        aside = self._box(self.aside) if self.aside else None
        out = []
        for url, e in self.spots:
            try:
                box = self._box(e)
                x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
                if url not in urls or box[2] - box[0] < 8 or box[3] - box[1] < 8 \
                        or not (area[0] <= x <= area[2] and area[1] < y < area[3]) \
                        or (aside and aside[0] <= x <= aside[2] and aside[1] <= y <= aside[3]) \
                        or not self._uncovered(hwnd, x, y, box):
                    continue
            except Exception:  # the message is gone
                continue
            last = next((o for o in reversed(out) if o[0] == url), None)
            if last and box[1] - last[1][3] < 60:  # the address and its preview belong together
                a = last[1]
                last[1] = min(a[0], box[0]), min(a[1], box[1]), max(a[2], box[2]), max(a[3], box[3])
            else:
                out.append([url, box, e])
        shown = {o[0] for o in out}
        for url, e in self.spots:  # the address is scrolled away, but the preview below it may still be in view
            if url in urls and url not in shown:
                try:
                    box = self._rest_of_message(hwnd, e, area)
                except Exception:
                    continue
                if box:
                    shown.add(url)
                    out.append([url, box, e])
        return [(url, self._clear(hwnd, url, e, box, area)) for url, box, e in out], area

    def _clear(self, hwnd, url, e, box, area):
        """The box, made wider until the button beside it (see floating.arrange) hides nothing such as the time."""
        before = self.cleared.get(url)
        if before and before[0] == (box, area):
            return before[1]
        try:
            wide = self._widened(hwnd, e, box, area)
        except Exception:  # the message is gone
            return box
        if len(self.cleared) > 200:
            self.cleared.clear()
        self.cleared[url] = (box, area), wide
        return wide

    def _widened(self, hwnd, e, box, area):
        message = self._message_of(e)
        if not message:
            return box
        scale = user32.GetDpiForWindow(wt.HWND(hwnd)) / 96 or 1
        size, gap, step = round(BUTTON_SIZE * scale), round(BUTTON_GAP * scale), round(6 * scale)
        left, top, right, bottom = box
        y = top - 4 if bottom - top > 2 * size else top + (bottom - top - size) // 2
        y = min(max(y, area[1] + 2), area[3] - size - 2)
        found, taken = message.FindAllBuildCache(DESCENDANTS, self.is_shown, self.boxes), []
        for i in range(found.Length):
            r = found.GetElement(i).CachedBoundingRectangle
            if r.right - r.left > 3 and r.top < y + size and r.bottom > y:
                taken.append((r.left, r.right))

        def free(x):
            return not any(a < x + size + 2 and b > x - 6 for a, b in taken)
        for x in range(right + 1 + gap, min(right + 200, area[2] - size - 4), step):
            if free(x):
                return left, top, x - gap - 1, bottom
        for x in range(left - gap - size, max(left - 200, area[0] + 4), -step):
            if free(x):
                return x + gap + size, top, max(right, area[2] - size), bottom  # no room on the right
        return box

    def _message_of(self, e):
        """The element of the whole message that holds e, or None."""
        walker = self.uia.RawViewWalker
        for n in range(40):
            if not e:
                return None
            if self._is_message(e) or n == 0 and e.CurrentControlType == LIST_ITEM:  # Telegram: the message itself
                return e
            e = walker.GetParentElement(e)
        return None

    def _rest_of_message(self, hwnd, e, area):
        """A box on the first visible line of the message that holds the link e, or None."""
        link = self._box(e)
        if link[3] < area[1] - 2000 or link[1] > area[3] or link[2] - link[0] < 8:
            return None
        message = self._message_of(e)
        if not message:
            return None
        whole = self._box(message)
        x = min(max(link[0], whole[0], area[0]) + 24, whole[2] - 4)
        for y in range(max(whole[1], area[1]) + 6, min(whole[3], area[3]) - 40, 24):
            if user32.GetAncestor(user32.WindowFromPoint(wt.POINT(x, y)), 2) != hwnd:
                continue
            a = self._box(self.uia.ElementFromPoint(self.point(x, y)))
            # a bar above the messages is not part of this one
            if a[0] >= whole[0] - 6 and a[1] >= whole[1] - 6 and a[2] <= whole[2] + 6 and a[3] <= whole[3] + 6:
                return link[0], y, max(link[2], link[0] + 200), y + 32
        return None

    @staticmethod
    def _is_message(e):
        kind = e.CurrentControlType
        return (kind == ROW or kind == LIST_ITEM and (e.CurrentAutomationId or "").startswith("chat-messages-")
                or kind == GROUP and bool(_LABEL.match((e.CurrentName or "") + " ")))

    def _uncovered(self, hwnd, x, y, box):
        """Whether the link itself is at this point, not a picture viewer, menu or other window above it."""
        if user32.GetAncestor(user32.WindowFromPoint(wt.POINT(x, y)), 2) != hwnd:
            return False
        a = self._box(self.uia.ElementFromPoint(self.point(x, y)))
        if a[0] >= box[0] - 6 and a[1] >= box[1] - 6 and a[2] <= box[2] + 6 and a[3] <= box[3] + 6:
            return True
        size = (box[2] - box[0]) * (box[3] - box[1])
        return (a[2] - a[0]) * (a[3] - a[1]) < 4 * size and a[0] <= box[0] and a[2] >= box[2]

    def _elements(self, root):
        """(element, control type, name) of everything below root, in reading order."""
        found = root.FindAllBuildCache(DESCENDANTS, self.all, self.full)
        for i in range(found.Length):
            e = found.GetElement(i)
            yield e, e.CachedControlType, str(e.CachedName or "")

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
        return newest_last(out)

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
        return newest_last(out) if any_message else None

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
        return newest_last(out) if inside else None

    def _telegram(self, root):
        chat = root.FindFirst(DESCENDANTS, self.is_telegram_chat)
        if not chat:
            return []
        out, links, fields, self.frame = [], [], {}, chat

        def finish():
            text = fields.get("time", "")
            day, at, clock = text.rpartition("at ")
            sent, sure = moment(read_clock(clock), read_day(day.strip() or "today") if at else None)
            sender = fields.get("sender", "").strip()
            out.extend(Shared(link, "You" if sender == "Me" else sender, sent, sure) for link in links)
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
        return newest_last(out)


class ChatWatcher(threading.Thread):
    """Calls on_chat(hwnd, name, links) while a chat is in front, on_chat(0, "", []) otherwise, and
    on_places(places, area) whenever the links move, appear or disappear (see Scanner.places)."""

    def __init__(self, on_chat, interval=1.5, on_places=None):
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
        self.gliding, due, earliest = 0, 0, 0
        while not self.stop.wait(0.12):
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
                due = min(due, max(now + 0.2, earliest))
            if now >= due:
                self._scan(hwnd)
                took = time.monotonic() - now
                due = time.monotonic() + max(self.interval, took * 8)  # go easy on slow, busy windows
                earliest = time.monotonic() + took * 8
            elif self.urls and self.marking and self.on_places:
                if self._follow(hwnd):  # it was scrolled, so other links may be on screen now
                    due = min(due, max(now + 0.3, earliest))
            elif not self.marking:
                self._show([])

    def _scan(self, hwnd):
        try:
            hit = self.scanner.scan(hwnd)
        except Exception as e:  # window closed or busy mid-scan; try again next round
            if type(e) not in self.failed:  # worth knowing, but not every second
                self.failed.add(type(e))
                logging.info("A chat window could not be read: %r", e)
            return
        self.urls = {s.url for s in hit[1]} if hit else set()
        self.on_chat(hwnd, *hit) if hit else self.on_chat(0, "", [])
        if self.on_places and self.marking and not self.gliding:
            self._look(hwnd)

    def _look(self, hwnd):
        try:
            self.still = self.scanner.moved(hwnd, None)[0]
            self._show(*self.scanner.places(hwnd, self.urls))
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
            self.gliding = 3  # quiet looks to wait for; smooth scrolling pauses in between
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
