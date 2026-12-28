"""The side card: list of reels, summaries, settings, extension guide and welcome page."""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import threading
import webbrowser

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QProgressBar, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

import ai
import core
from widgets import (BACK, CLOSE, DARK, DISLIKE, DOWN, GREEN, LIGHT, LIKE, MORE, SEARCH, SETTINGS, UP, Check, Combo,
                     EdgeTab, Floating, Flow, RowButton, button, chip, icon_button, is_dark, label, logo_pixmap,
                     paint_logo, style)

BUSY = ("queued", "downloading", "summarizing")
WAITING = ("new", "error")
CARD_W, SHADOW = 392, 12
PAGE = 30  # cards shown before "Show more"
LIST, SETTINGS_PAGE, GUIDE, WELCOME, KEYS, ADD_KEY = range(6)
TOPICS = ["Tech", "Study", "Career", "Science", "News", "Business", "Comedy", "Sports", "Gaming", "Music",
          "Movies", "Food", "Travel", "Fitness", "Fashion", "Animals", "DIY", "Religion"]
LANGUAGES = ["English", "Bangla", "Hindi", "Urdu", "Arabic", "Spanish", "French", "German", "Indonesian",
             "Portuguese", "Turkish"]
GOOGLE_KEY = "https://aistudio.google.com/apikey"


def verdict(score):
    return "Watch" if score >= 7 else "Maybe" if score >= 5 else "Skip"


def when(sent, day_known=True):
    """Today, 2:01 PM"""
    t = dt.datetime.fromtimestamp(sent)
    clock, days = f"{t:%I:%M %p}".lstrip("0"), (dt.date.today() - t.date()).days
    if not day_known:
        return clock
    day = "Today" if days == 0 else "Yesterday" if days == 1 else f"{t:%A}" if 1 < days < 7 else \
        f"{t:%b} {t.day}" + (f", {t.year}" if t.year != dt.date.today().year else "")
    return f"{day}, {clock}".replace(" ", "\u00a0")  # keep it on one line


def shared_by(it):
    """Rahim on Instagram · Today, 2:01 PM"""
    chat, who = it.get("chat", ""), it.get("from", "")
    place = f"{who} on {chat}" if who and chat else who or chat
    return " · ".join(x for x in (place, when(it["sent"], it.get("day_known", True)) if it.get("sent") else "") if x)


def plural(n, word):
    return f"{n} {word}{'s' * (n != 1)}"


class ReelCard(QFrame):
    def __init__(self, app, it, colors, mark):
        super().__init__()
        self.app, self.it, self.colors, self.mark = app, it, colors, mark
        st = it["status"]
        self.selectable = st in WAITING
        self.setObjectName("reel")
        self.setProperty("picked", bool(it["picked"] and self.selectable))
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 8)
        row.setSpacing(12)
        row.addWidget(self._thumb(), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        row.addLayout(col, 1)

        if st == "done":
            word = verdict(it["score"])
            top = QHBoxLayout()
            top.addWidget(label(f"{word}  {it['score']}/10", {"Watch": "yes", "Maybe": "mid", "Skip": "no"}[word], False))
            if it.get("opened"):
                top.addWidget(label("Opened", "dim", False))
            top.addStretch()
            col.addLayout(top)
        title = it["title"] or ("Reel" if it.get("note") else "Loading details...")
        col.addWidget(label(title if len(title) <= 90 else title[:88] + "...", "h2"))
        if shared_by(it):
            col.addWidget(label(shared_by(it), "ok"))
        meta = " · ".join(x for x in (it.get("by"), it.get("category")) if x)
        if meta:
            col.addWidget(label(meta, "dim"))
        if st == "done":
            col.addWidget(label(it["summary"]))
            col.addWidget(label(it["reason"], "dim"))
        elif st == "error":
            col.addWidget(label(it.get("error", "Something went wrong"), "err"))
        elif st in BUSY:
            col.addWidget(label(it.get("wait") or {"queued": "Waiting its turn", "downloading": "Downloading",
                                                   "summarizing": "AI is watching it"}[st], "dim"))
        elif it.get("note") and not it["title"]:
            col.addWidget(label(it["note"], "dim"))
        acts = QHBoxLayout()
        acts.setSpacing(2)
        if self.selectable:
            acts.addWidget(button("Try again" if st == "error" else "Summarize", lambda: app.start([it]), "link"))
        acts.addWidget(button("Open reel", lambda: app.open_reel(it), "link"))
        acts.addStretch()
        if st == "done":
            for symbol, name, value in ((LIKE, "Good pick for me", True), (DISLIKE, "Not for me", False)):
                b = icon_button(symbol, name, lambda v=value: app.rate(it, v))
                b.setFixedSize(28, 28)
                b.setCheckable(True)
                b.setChecked(it.get("like") is value)
                acts.addWidget(b)
        if st not in BUSY:
            more = icon_button(MORE, "More", lambda: self._menu(more))
            more.setFixedSize(28, 28)
            acts.addWidget(more)
        col.addLayout(acts)
        if self.selectable:
            self.setCursor(Qt.PointingHandCursor)
            self.check = Check()
            self.check.setAccessibleName("Select " + title)
            self.check.setChecked(it["picked"])
            self.check.toggled.connect(self._picked)
            row.addWidget(self.check, 0, Qt.AlignTop)

    def _menu(self, at):
        it, copy = self.it, self.app.copy
        m = QMenu(self)
        if it["status"] == "done":
            m.addAction("Copy summary", lambda: copy(f"{it['title']}\n{it['summary']}\n{it['url']}",
                                                    "Summary copied"))
            m.addAction("Summarize again", lambda: self.app.start([it]))
        m.addAction("Copy link", lambda: copy(it["url"], "Link copied"))
        m.addSeparator()
        m.addAction("Remove", lambda: self.app.remove(it["id"]))
        m.popup(at.mapToGlobal(at.rect().bottomLeft()))

    def _thumb(self):
        w, h = 62, 88
        pm = QPixmap(w * 2, h * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), 8, 8)
        p.setClipPath(path)
        p.fillRect(0, 0, w, h, QColor(self.colors["line"]))
        img = QPixmap(str(core.thumb_path(self.it["id"]))) if self.it.get("thumb_file") else QPixmap()
        if not img.isNull():
            k = max(w / img.width(), h / img.height())
            iw, ih = img.width() * k, img.height() * k
            p.drawPixmap(QRectF((w - iw) / 2, (h - ih) / 2, iw, ih), img, QRectF(img.rect()))
        else:
            paint_logo(p, 19, 32, 24)
        sec = self.it["seconds"]
        if sec:
            f = QFont("Segoe UI")
            f.setPixelSize(10)
            p.setFont(f)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            box = QRectF(w - 35, h - 19, 31, 15)
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("white"))
            p.drawText(box, Qt.AlignCenter, f"{sec // 60}:{sec % 60:02}")
        p.end()
        out = QLabel()
        out.setPixmap(pm)
        return out

    def _picked(self, on):
        self.it["picked"] = on
        self.setProperty("picked", on)
        self.style().unpolish(self)
        self.style().polish(self)
        self.app.card.update_footer()

    def mouseReleaseEvent(self, e):
        if self.selectable and e.button() == Qt.LeftButton:
            self.check.toggle()

    def mouseDoubleClickEvent(self, e):
        pass  # the two clicks already ticked and unticked it


class SideCard(Floating):
    def __init__(self, app):
        super().__init__()
        self.app, self.tab, self.filter, self.limit = app, "new", "", PAGE
        self.setWindowTitle("ReelSense")
        self.shown, self.home, self.spot = False, QRect(), QRect()
        self.grown, self.moving, self.stale = 0.0, False, False
        self.cards, self.toast_action = {}, None
        self.grow = QVariantAnimation(self)
        self.grow.valueChanged.connect(self._growing)
        self.grow.finished.connect(self._grow_done)
        outer = QVBoxLayout(self)
        m = SHADOW + 16
        outer.setContentsMargins(m, m - 2, m, m)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        self.veil = QGraphicsOpacityEffect(self.pages)  # hides the content while the panel moves
        self.veil.setOpacity(0)
        self.pages.setGraphicsEffect(self.veil)
        self.fade = QPropertyAnimation(self.veil, b"opacity")
        self.fade.setDuration(130)
        self.fade.setEndValue(1.0)
        self.fade.finished.connect(lambda: self.veil.setEnabled(not self.shown))
        for page in (self._list_page(), self._settings_page(), self._guide_page(), self._welcome_page(),
                     self._keys_page(), self._add_page()):
            self.pages.addWidget(page)
        self.apply_theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _: self.apply_theme())

    def apply_theme(self):
        self.colors = DARK if is_dark() else LIGHT
        pal = QGuiApplication.palette()
        pal.setColor(QPalette.Accent, QColor(GREEN))
        pal.setColor(QPalette.Highlight, QColor(GREEN))
        pal.setColor(QPalette.PlaceholderText, QColor(self.colors["dim"]))
        self.setPalette(pal)
        self.setStyleSheet(style(self.colors))
        self.render_list()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # the panel grows out of the edge tab: t = 0 is the tab, t = 1 the full card
        t, m = self.grown, SHADOW
        full = QRectF(self.rect()).adjusted(m, m, -m, -m)
        tab = QRectF(self.spot.translated(-self.home.topLeft())).adjusted(0, 0, 14, 0)
        if not self.shown:  # closing ends just behind the screen edge
            tab.translate(EdgeTab.W, 0)
        a, b = tab.topLeft() * (1 - t) + full.topLeft() * t, \
            tab.bottomRight() * (1 - t) + full.bottomRight() * t
        r, radius = QRectF(a, b), 13 + 3 * t
        p.setPen(Qt.NoPen)
        if not self.moving:  # the soft shadow is skipped while moving, to keep every frame light
            for i in range(m):
                p.setBrush(QColor(0, 0, 0, 5))
                p.drawRoundedRect(r.adjusted(i - m, i - m, m - i, m - i), 26 - i, 26 - i)
        p.setPen(QPen(QColor(self.colors["line"]), 1))
        p.setBrush(QColor(self.colors["bg"]))
        p.drawRoundedRect(r, radius, radius)

    # ----- page building -----
    def _page(self, title="", back=None):
        """A page with an optional heading and a scrolling body. Returns (page, body layout, page layout)."""
        page = QWidget(objectName="page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        if title:
            head = QHBoxLayout()
            head.addWidget(icon_button(BACK, "Back", back))
            head.addWidget(label(title, "h1"), 1)
            head.addWidget(icon_button(CLOSE, "Close", self.app.close_card))
            outer.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName("body")
        body = QWidget(objectName="body")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(6)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        page.scroll = scroll
        return page, v, outer

    # ----- list page -----
    def _list_page(self):
        page = QWidget(objectName="page")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(4)
        icon = QLabel()
        icon.setPixmap(logo_pixmap(30))
        head.addWidget(icon)
        head.addSpacing(6)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("ReelSense", "h1"))
        self.where = label("", "dim")
        names.addWidget(self.where)
        head.addLayout(names, 1)
        self.find_btn = icon_button(SEARCH, "Search (Ctrl+F)", lambda: self.toggle_search())
        head.addWidget(self.find_btn)
        head.addWidget(icon_button(SETTINGS, "Settings", self.show_settings))
        head.addWidget(icon_button(CLOSE, "Close (Esc)", self.app.close_card))
        v.addLayout(head)

        tabs = QFrame(objectName="tabs")
        t = QHBoxLayout(tabs)
        t.setContentsMargins(3, 3, 3, 3)
        self.tabs, group = {}, QButtonGroup(self)
        for key in ("new", "done"):
            b = button("", lambda k=key: self.set_tab(k), "tab")
            b.setCheckable(True)
            group.addButton(b)
            t.addWidget(b, 1)
            self.tabs[key] = b
        self.tabs["new"].setChecked(True)
        v.addWidget(tabs)

        self.search = QLineEdit(placeholderText="Search titles, people and summaries", clearButtonEnabled=True)
        self.search.setAccessibleName("Search reels")
        self.search.textChanged.connect(lambda _: self._refilter())
        self.search.hide()
        v.addWidget(self.search)

        self.chips = QWidget(objectName="body")
        self.chip_flow, self.chip_state = Flow(), None
        self.chips.setLayout(self.chip_flow)
        v.addWidget(self.chips)

        self.banner = QFrame(objectName="banner")
        b = QHBoxLayout(self.banner)
        b.setContentsMargins(12, 6, 4, 6)
        b.setSpacing(2)
        self.banner_text = label("")
        b.addWidget(self.banner_text, 1)
        self.banner_go = button("", lambda: self.banner_slot(), "link")
        b.addWidget(self.banner_go)
        self.banner_x = icon_button(CLOSE, "Hide this tip", lambda: self.app.save(no_taste_tip=True))
        self.banner_x.setFixedSize(26, 26)
        b.addWidget(self.banner_x)
        v.addWidget(self.banner)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setObjectName("body")
        body = QWidget(objectName="body")
        self.rows = QVBoxLayout(body)
        self.rows.setContentsMargins(0, 0, 4, 0)
        self.rows.setSpacing(8)
        self.empty = QWidget(objectName="body")
        e = QVBoxLayout(self.empty)
        e.setContentsMargins(30, 50, 30, 0)
        e.setSpacing(10)
        self.empty_text = label("", "dim")
        self.empty_text.setAlignment(Qt.AlignCenter)
        e.addWidget(self.empty_text)
        self.empty_go = button("", lambda: self.empty_slot(), "soft")
        e.addWidget(self.empty_go, 0, Qt.AlignCenter)
        self.rows.addWidget(self.empty)
        self.more = button("Show more", self._show_more, "soft")
        self.rows.addWidget(self.more)
        self.rows.addStretch()
        self.scroll.setWidget(body)
        v.addWidget(self.scroll, 1)

        self.toast = QFrame(objectName="toast")
        b = QHBoxLayout(self.toast)
        b.setContentsMargins(12, 4, 6, 4)
        self.toast_text = label("")
        self.toast_text.setMinimumHeight(28)
        b.addWidget(self.toast_text, 1)
        self.undo_btn = button("Undo", self._undo)
        b.addWidget(self.undo_btn)
        self.toast.hide()
        self.toast_timer = QTimer(self, singleShot=True, interval=7000, timeout=self._toast_done)
        v.addWidget(self.toast)

        self.progress_row = QWidget(objectName="body")
        b = QHBoxLayout(self.progress_row)
        b.setContentsMargins(0, 0, 0, 0)
        self.progress_text = label("", "dim")
        b.addWidget(self.progress_text, 1)
        b.addWidget(button("Stop", self.app.stop_batch, "link"))
        v.addWidget(self.progress_row)
        self.progress = QProgressBar(textVisible=False)
        self.progress.setFixedHeight(4)
        v.addWidget(self.progress)

        foot = QHBoxLayout()
        self.side = button("", self._side_action)
        self.stats = label("", "dim")
        self.go = button("", self.app.start_selected, "main")
        self.wipe = button("", self._clear)
        foot.addWidget(self.side)
        foot.addWidget(self.wipe)
        foot.addWidget(self.stats, 1)
        foot.addWidget(self.go, 1)
        v.addLayout(foot)
        return page

    def show_toast(self, text, undo=False):
        if not undo and self.toast.isVisible() and self.undo_btn.isVisible():
            self.app.forget_removed()
        self.toast_text.setText(text)
        self.undo_btn.setVisible(undo)
        self.toast.show()
        self.toast_timer.start(7000 if undo else 2500)

    def show_undo(self, text):
        self.show_toast(text, True)

    def _undo(self):
        self.toast_timer.stop()
        self.toast.hide()
        self.app.undo()

    def _toast_done(self):
        self.toast.hide()
        self.app.forget_removed()

    def set_tab(self, key):
        self.tab, self.filter, self.limit = key, "", PAGE
        self.tabs[key].setChecked(True)
        self.render_list()
        self.scroll.verticalScrollBar().setValue(0)

    def toggle_search(self, on=None):
        on = self.search.isHidden() if on is None else on
        self.search.setVisible(on)
        if on:
            self.activateWindow()
            self.search.setFocus()
        else:
            self.search.clear()

    def _refilter(self, value=None):
        if value is not None:
            self.filter = value
        self.limit = PAGE
        self.render_list()

    def _show_more(self):
        self.limit += PAGE
        self.render_list()

    def _matches(self, it):
        if self.filter and self.filter != (verdict(it["score"]) if self.tab == "done" else it["chat"]):
            return False
        words = self.search.text().lower().split()
        text = " ".join(str(it.get(k) or "") for k in
                        ("title", "caption", "by", "from", "chat", "category", "summary")).lower()
        return all(w in text for w in words)

    def _chips(self, items):
        """Filters: by chat for new reels, by verdict for summaries."""
        if self.tab == "done":
            names = [n for n in ("Watch", "Maybe", "Skip") if any(verdict(i["score"]) == n for i in items)]
        else:
            names = list(dict.fromkeys(i["chat"] for i in items if i["chat"]))
        if self.filter not in names:
            self.filter = ""
        state = (tuple(names), self.filter)
        if state == self.chip_state:
            return
        self.chip_state = state
        self.chip_flow.clear()
        if len(names) > 1:
            for name in ["", *names]:
                self.chip_flow.addWidget(chip(name or "All", name == self.filter,
                                              lambda _, n=name: self._refilter(n)))
        self.chips.setVisible(len(names) > 1)
        self.chips.updateGeometry()

    def _banner(self):
        s, app = self.app.settings, self.app
        text = go = ""
        if not s["keys"]:
            text, go, self.banner_slot = "Add a free AI key to get summaries.", "Add key", self.show_keys
        elif app.update:
            text, go, self.banner_slot = f"ReelSense {app.update[0]} is ready.", "Update", app.install_update
        elif app.needs_extension():
            text, go, self.banner_slot = (f"{app.chat} can hide reels in the browser. Add the ReelSense extension "
                                          "once to see them all."), "Set up", self.show_guide
        elif not (s["topics"] or s["interests"] or s["ratings"] or s.get("no_taste_tip")):
            text, go, self.banner_slot = "Tell ReelSense what you enjoy to get better scores.", "Choose", self.show_settings
        self.banner_text.setText(text)
        self.banner_go.setText(go)
        self.banner_x.setVisible(go == "Choose")
        name = "tip" if go == "Choose" else "banner"
        if self.banner.objectName() != name:
            self.banner.setObjectName(name)
            self.banner.setStyleSheet(self.banner.styleSheet())  # apply the other colour
        self.banner.setVisible(bool(text))

    def render_list(self):
        if self.moving:  # rebuilding now would make the animation stutter
            self.stale = True
            return
        items, app = self.app.items, self.app
        done = [i for i in items if i["status"] == "done"]
        todo = [i for i in items if i["status"] != "done"]
        self.tabs["new"].setText(f"To check  {len(todo)}" if todo else "To check")
        self.tabs["done"].setText(f"Summaries  {len(done)}" if done else "Summaries")
        self.where.setText("Paused: not reading chats" if app.watcher_paused() else
                           f"{app.chat}: {plural(app.chat_links, 'reel')} in this chat" if app.chat
                           else "Open a chat to find reels")
        self._banner()
        left = sum(i["status"] in BUSY for i in items)
        total = max(app.batch, left)
        self.progress.setVisible(left > 0)
        self.progress_row.setVisible(left > 0)
        if left:
            self.progress.setMaximum(total)
            self.progress.setValue(total - left)
            self.progress_text.setText(next((i["wait"] for i in items if i["status"] in BUSY and i.get("wait")),
                                            f"{total - left} of {total} done"))
        pool = todo if self.tab == "new" else done
        self._chips(pool)
        self.matching = [i for i in pool if self._matches(i)]
        shown = self.matching[:self.limit]

        # Keep every card that did not change; replacing them all would flicker and lose the focus.
        old, self.cards = self.cards, {}
        for it in shown:
            mark = json.dumps([self.colors["bg"], str(dt.date.today()), {k: v for k, v in it.items() if k != "picked"}], default=str)
            w = old.get(it["id"])
            if w is None or w.mark != mark or w.it is not it:
                w = ReelCard(app, it, self.colors, mark)
            else:
                del old[it["id"]]
                if w.selectable:
                    w.check.setChecked(it["picked"])
            self.cards[it["id"]] = w
        for w in old.values():
            self.rows.removeWidget(w)
            w.hide()
            w.deleteLater()
        for n, w in enumerate(self.cards.values()):
            if self.rows.itemAt(n).widget() is not w:
                self.rows.insertWidget(n, w)
        rest = len(self.matching) - len(shown)
        self.more.setText(f"Show more ({rest} left)")
        self.more.setVisible(rest > 0)
        self._empty(bool(pool))
        self.update_footer()

    def _empty(self, filtered):
        text, go = "", ""
        if not self.matching:
            app = self.app
            if filtered:
                text, go, self.empty_slot = "Nothing matches your search.", "Clear search", self._clear_search
            elif self.tab == "done":
                text = "Pick some reels under To check. Their summaries will appear here, newest first."
            elif app.chat and not app.chat_links:
                text = (f"No reel links found in this {app.chat} chat yet. Scroll up to load older messages, "
                        "or copy a reel's link.")
            elif app.chat:
                text = "You're all caught up. New reels from your chats will appear here."
            else:
                text = "Open a chat and the reels your friends sent will appear here."
        self.empty_text.setText(text)
        self.empty_go.setText(go)
        self.empty_go.setVisible(bool(go))
        self.empty.setVisible(bool(text))

    def _clear_search(self):
        self.filter = ""
        self.toggle_search(False)
        self.render_list()

    def _selectable(self):
        return [i for i in self.app.items if i["status"] in WAITING]

    def update_footer(self):
        n = sum(i["picked"] for i in self._selectable())
        self.wipe.setText(f"Clear {len(self._to_clear())}" if self.tab == "new" and n else f"Clear {self.filter or 'all'}")
        self.wipe.setVisible(bool(self._to_clear()))
        self.go.setVisible(self.tab == "new")
        self.stats.setVisible(self.tab == "done")
        self.go.setEnabled(n > 0)
        self.go.setText(f"Summarize {plural(n, 'reel')}" if n else "Summarize")
        if self.tab == "new":
            can = self._pickable()
            self.side.setText("Unpick all" if can and all(i["picked"] for i in can) else "Pick all")
            self.side.setVisible(bool(can))
        else:
            self.side.hide()
            done = [i for i in self.app.items if i["status"] == "done"]
            saved = sum(i["seconds"] for i in done if i["score"] < 7) // 60
            good = sum(i["score"] >= 7 for i in done)
            self.stats.setText(f"{good} worth watching" + (f", about {saved} min saved" if saved else "")
                               if done else "")

    def _pickable(self):
        """What "Pick all" picks: not the links that could not be looked up, unless there is nothing else."""
        can = [i for i in self.matching if i["status"] in WAITING]
        return [i for i in can if i["title"] or not i.get("note")] or can

    def _side_action(self):
        can = self._pickable()
        on = not all(i["picked"] for i in can)
        for i in can:
            i["picked"] = on
        self.render_list()

    def _to_clear(self):
        """The picked reels, or everything shown when none is picked. Reels being summarized stay."""
        free = [i for i in self.matching if i["status"] not in BUSY]
        return self.tab == "new" and [i for i in self._selectable() if i["picked"]] or free

    def _clear(self):
        self.app.clear(self._to_clear())

    # ----- settings page -----
    def _settings_page(self):
        page, v, _ = self._page("Settings", self._leave_settings)

        def section(text):
            if v.count():
                v.addSpacing(10)
                v.addWidget(QFrame(objectName="rule"))
                v.addSpacing(8)
            v.addWidget(label(text, "h1"))

        def field(text, widget):
            v.addSpacing(4)
            v.addWidget(label(text, "h2"))
            v.addWidget(widget)
            widget.setAccessibleName(text)
            return widget

        section("AI summaries")
        self.usage = label("", "dim")
        v.addWidget(self.usage)
        v.addWidget(button("Manage AI keys", self.show_keys, "soft"))

        section("Your taste")
        v.addWidget(label("Pick what you enjoy. Thumbs up and down on summaries teach it more.", "dim"))
        self.topic_flow = Flow()
        self.topic_box = QWidget(objectName="body")
        self.topic_box.setLayout(self.topic_flow)
        v.addWidget(self.topic_box)
        self.f_int = field("Anything else?", QLineEdit(placeholderText="Python tips, football highlights"))
        self.f_int.editingFinished.connect(lambda: self.app.save(interests=self.f_int.text().strip()))
        self.f_lang = field("Summary language", Combo(editable=True))
        self.f_lang.addItems(LANGUAGES)
        self.f_lang.currentTextChanged.connect(lambda t: self.app.save(language=t.strip() or "English"))

        section("How it works")

        def check(text, name):
            c = Check(text)
            c.toggled.connect(lambda on: self.app.save(**{name: on}))
            v.addWidget(c)
            return c
        self.f_auto = check("Summarize new reels by itself", "auto")
        self.f_mine = check("Skip reels I sent myself", "skip_mine")
        self.f_button = check("Show a button on reels and reel links", "page_button")
        self.f_clip = check("Also catch reel links I copy", "clipboard")
        self.f_keep = check("Keep the videos it summarizes", "keep_videos")
        v.addWidget(label("Otherwise they only stay in Windows' temporary folder until the summary is ready.", "dim"))
        v.addWidget(button("Open the videos folder", self._videos_folder, "link"), 0, Qt.AlignLeft)
        self.f_update = check("Download new versions by itself", "updates")
        self.f_start = Check("Start when I sign in to Windows")
        self.f_start.toggled.connect(self.app.set_autostart)
        v.addWidget(self.f_start)
        self.f_theme = field("Theme", Combo())
        for text, value in (("Same as Windows", "system"), ("Light", "light"), ("Dark", "dark")):
            self.f_theme.addItem(text, value)
        self.f_theme.currentIndexChanged.connect(lambda _: self.app.save(theme=self.f_theme.currentData()))
        self.f_cook = field("Sign-in for private reels", Combo())
        self.f_cook.addItem("Off", "none")
        self.f_cook.addItem("Use my Firefox sign-in", "firefox")
        self.f_cook.currentIndexChanged.connect(lambda _: self.app.save(cookies=self.f_cook.currentData()))
        v.addWidget(label("Chrome and Edge lock their sign-ins, so only Firefox works here.", "dim"))

        section("Instagram and Messenger websites")
        self.ext_state = label("", "dim")
        v.addWidget(self.ext_state)
        v.addWidget(button("Show setup steps", self.show_guide, "soft"))

        section("About")
        self.about = label("", "dim")
        v.addWidget(self.about)
        self.version_btn = button("Check for a new version", self._new_version, "soft")
        v.addWidget(self.version_btn)
        self.update_btn = button("Update downloader", self._update_downloader, "soft")
        v.addWidget(self.update_btn)
        v.addWidget(label("Run this if reels stop downloading. Sites change often and the fix is usually an update.",
                          "dim"))
        v.addSpacing(6)
        v.addWidget(label("ReelSense only picks up video links from chats, with who sent them and when, and keeps "
                          "that on this PC. It never collects your messages. Reels you "
                          "summarize are sent to the AI platforms whose keys you add. Free plans, including "
                          "Google's, may use that content to improve their products.", "dim"))
        v.addWidget(button("Open problem log", self._open_log, "link"), 0, Qt.AlignLeft)
        v.addStretch()
        self.app.key_checked.connect(self._key_checked)
        self.app.updated.connect(self._updated)
        return page

    def _topics(self, flow):
        flow.clear()
        for name in TOPICS:
            flow.addWidget(chip(name, name in self.app.settings["topics"], lambda on, n=name: self.app.set_topic(n, on)))

    def show_settings(self):
        s = dict(self.app.settings)
        self.filling = True  # filling the form must not count as the user changing it
        self.f_int.setText(s["interests"])
        self.f_lang.setCurrentText(s["language"])
        for box, value in ((self.f_theme, s["theme"]), (self.f_cook, s["cookies"])):
            box.setCurrentIndex(max(0, box.findData(value)))
        for box, value in ((self.f_auto, s["auto"]), (self.f_mine, s["skip_mine"]), (self.f_button, s["page_button"]),
                           (self.f_clip, s["clipboard"]), (self.f_keep, s["keep_videos"]), (self.f_update, s["updates"]),
                           (self.f_start, self.app.autostart())):
            box.setChecked(value)
        self._topics(self.topic_flow)
        self.filling = False
        self.about.setText(f"ReelSense {core.VERSION}, downloader {self.app.downloader}")
        self.version_btn.setVisible(core.installed())
        if self.version_btn.isEnabled():
            self.show_update()
        if self.update_btn.isEnabled():
            self.update_btn.setText("Update downloader")
        self.refresh_status()
        self._go(SETTINGS_PAGE)
        self.pages.currentWidget().scroll.verticalScrollBar().setValue(0)

    filling = False

    def refresh_status(self):
        n = ai.usage.today()
        keys = len(self.app.settings["keys"])
        self.usage.setText(f"{plural(keys, 'AI key')} in use, {plural(n, 'AI request')} today. "
                           f"Google's daily limits reset at {ai.clock(ai.until_reset())}.")
        ok = self.app.extension_ok()
        text = "Extension connected." if ok else "Extension not connected yet."
        for w in (self.ext_state, self.guide_state):
            w.setText(text)
            w.setObjectName("ok" if ok else "dim")
            w.style().unpolish(w)
            w.style().polish(w)

    def _leave_settings(self):
        self.app.save(interests=self.f_int.text().strip())
        self._go(LIST)
        self.render_list()

    def _message(self, text, ok=False):
        for w in (self.key_msg, self.w_msg):
            w.setText(text)
            w.setObjectName("ok" if ok else "err")
            w.style().unpolish(w)
            w.style().polish(w)
            w.setVisible(bool(text))

    def _go(self, page):
        self.pages.setCurrentIndex(page)
        self.setFocus()  # otherwise the first button on the page would light up

    def _key_checked(self, message, added):
        for b, text in ((self.add_btn, "Test and add"), (self.w_go, "Get started")):
            b.setEnabled(True)
            b.setText(text)
        page = self.pages.currentIndex()
        if not added:
            self._message(message)
        elif page == WELCOME:
            self._go(LIST)
            self.render_list()
        else:
            self.f_key.clear()
            if page in (KEYS, ADD_KEY):
                self.open_key = self.app.settings["keys"][-1]["id"]
                self._list_keys(message or "Key added. It works.")

    # ----- AI keys page -----
    open_key, removing = "", ""  # ids of the key showing its details, and of the one about to be removed

    def _keys_page(self):
        page, v, outer = self._page("AI keys", self._leave_keys)
        self.keys_note = label("", "ok")
        v.addWidget(self.keys_note)
        self.keys_help = label("", "dim")
        v.addWidget(self.keys_help)
        box = QWidget(objectName="body")
        self.key_rows = QVBoxLayout(box)
        self.key_rows.setContentsMargins(0, 4, 0, 0)
        self.key_rows.setSpacing(8)
        v.addWidget(box)
        self.retry_btn = button("Try the limited keys again now", self._retry_keys, "link")
        v.addWidget(self.retry_btn, 0, Qt.AlignLeft)
        v.addStretch()
        outer.addWidget(button("Add a key", self.show_add, "main"))
        self.app.models_loaded.connect(self._models_loaded)
        return page

    def show_keys(self):
        """Open the page from the list or the settings."""
        self.keys_from = self.pages.currentIndex()
        keys = self.app.settings["keys"]
        self.open_key = keys[0]["id"] if len(keys) == 1 else ""
        if not keys:
            self.show_add()
            return
        self._list_keys()

    def _list_keys(self, note=""):
        self.removing = ""
        self.keys_note.setText(note)
        self.keys_note.setVisible(bool(note))
        self.refresh_keys()
        self._go(KEYS)
        self.app.load_models()

    def _models_loaded(self):
        if self.pages.currentIndex() == KEYS:
            self.refresh_keys()

    def _leave_keys(self):
        if self.keys_from == SETTINGS_PAGE:
            self.show_settings()
        else:
            self._go(LIST)
            self.render_list()

    def _retry_keys(self):
        self.app.retry_keys()
        self.refresh_keys()

    def refresh_keys(self):
        while self.key_rows.count():
            w = self.key_rows.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        keys = self.app.settings["keys"]
        states = [ai.key_state(k) for k in keys]
        for n, entry in enumerate(keys):
            self.key_rows.addWidget(self._key_row(n, entry, len(keys), *states[n]))
        self.keys_help.setText(
            "No keys yet. Add one to get summaries." if not keys else
            "Add a second key and ReelSense switches to it when this one runs out." if len(keys) == 1 else
            "Used from top to bottom. When one runs out, the next takes over.")
        self.retry_btn.setVisible(any(kind != "ok" for _, kind in states))

    def _toggle_key(self, key_id):
        self.open_key, self.removing = "" if self.open_key == key_id else key_id, ""
        self.refresh_keys()

    def _key_row(self, n, entry, total, text, kind):
        key_id, platform, opened = entry["id"], entry["platform"], entry["id"] == self.open_key
        row = QFrame(objectName="reel")
        v = QVBoxLayout(row)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        name = ai.PLATFORMS.get(platform, {}).get("name", platform)
        v.addWidget(RowButton("row", name, text, lambda: self._toggle_key(key_id), kind,
                              (str(n + 1), {"ok": "yes", "dim": "mid", "err": "no"}[kind]),
                              f"\u2022\u2022{entry['key'][-4:]}", UP if opened else DOWN))
        if opened:
            more = QVBoxLayout()
            more.setContentsMargins(12, 0, 12, 12)
            more.setSpacing(6)
            v.addLayout(more)
            more.addWidget(QFrame(objectName="rule"))
            self._key_details(more, n, entry, total)
        return row

    def _key_details(self, v, n, entry, total):
        key_id, platform = entry["id"], entry["platform"]
        problem, states = ai.usage.problem(key_id), ai.model_states(entry)
        if problem:
            v.addWidget(label(problem, "err"))
        elif states is None:
            v.addWidget(label("Models could not be listed yet. They appear here once Google answers.", "dim"))
        else:
            for name, used, text, kind in states[:12]:
                line = QHBoxLayout()
                line.setSpacing(8)
                line.addWidget(label(name), 1)
                if used:
                    line.addWidget(label(f"{used} today", "dim", wrap=False))
                line.addWidget(label(text, kind, wrap=False))
                v.addLayout(line)
            if len(states) > 12:
                v.addWidget(label(f"And {len(states) - 12} more", "dim"))
        if platform != "google":
            paid = Check("Allow models that can cost money")
            paid.setChecked(bool(entry.get("paid")))
            paid.toggled.connect(lambda on: (self.app.allow_paid(key_id, on),
                                             QTimer.singleShot(0, self, self.refresh_keys)))
            v.addWidget(paid)
        v.addSpacing(4)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        v.addLayout(actions)
        if self.removing == key_id:  # a removed key cannot be brought back, so ask first
            actions.addWidget(label("Remove this key?", "h2", wrap=False), 1)
            actions.addWidget(button("Cancel", lambda: self._ask_remove("")))
            actions.addWidget(button("Remove", lambda: self._remove_key(key_id), "danger"))
            return
        for symbol, name, step in ((UP, "Use earlier", -1), (DOWN, "Use later", 1)):
            if total > 1:
                b = icon_button(symbol, name, lambda s=step: (self.app.move_key(key_id, s), self.refresh_keys()))
                b.setEnabled(0 <= n + step < total)
                actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(button("Remove key", lambda: self._ask_remove(key_id)))

    def _ask_remove(self, key_id):
        self.removing = key_id
        self.refresh_keys()

    def _remove_key(self, key_id):
        self.app.remove_key(key_id)
        self.removing = ""
        self.keys_note.hide()
        self.refresh_keys()

    # ----- adding a key -----
    CHOICES = (("google", "Google AI Studio", "Best choice. Free, with the most models"),
               ("openrouter", "OpenRouter", "Free, 50 requests a day"),
               ("alibaba", "Alibaba", "Free for 90 days, then it charges"),
               ("", "Another platform", ""))
    PREFIXES = {"AIza": "google", "sk-or-": "openrouter", "nvapi-": "nvidia"}  # how some keys begin

    def _add_page(self):
        page, v, outer = self._page("Add a key", self._leave_add)
        v.addWidget(label("1. Choose a platform", "h2"))
        self.choices, group = {}, QButtonGroup(self)
        others = [p for p in ai.platform_list() if p[0] not in [c[0] for c in self.CHOICES]]
        for platform, name, text in self.CHOICES:
            b = RowButton("choice", name, text or f"{len(others)} more, most of them paid",
                          lambda p=platform: self._platform_changed())
            b.setCheckable(True)
            group.addButton(b)
            self.choices[platform] = b
            v.addWidget(b)
        self.f_platform = Combo()
        self.f_platform.setAccessibleName("Another platform")
        self.f_platform.setMaxVisibleItems(12)
        for platform, name, free in others:
            self.f_platform.addItem(f"{name}  (free option)" if free else name, platform)
        self.f_platform.currentIndexChanged.connect(lambda _: self._platform_changed())
        v.addWidget(self.f_platform)
        v.addSpacing(10)
        v.addWidget(label("2. Get your key", "h2"))
        self.platform_note = label("", "dim")
        v.addWidget(self.platform_note)
        self.site_btn = button("", lambda: webbrowser.open(
            ai.SITES.get(self._platform()) or ai.PLATFORMS[self._platform()]["site"]), "soft")
        v.addWidget(self.site_btn)
        v.addSpacing(10)
        v.addWidget(label("3. Paste it here", "h2"))
        line = QHBoxLayout()
        line.setSpacing(6)
        self.f_key = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Your key")
        self.f_key.setAccessibleName("Your key")
        self.f_key.returnPressed.connect(self._add_key)
        self.f_key.textChanged.connect(self._key_typed)
        line.addWidget(self.f_key, 1)
        line.addWidget(button("Paste", self._paste_key, "soft"))
        v.addLayout(line)
        self.f_paid = Check("Allow models that can cost money")
        v.addWidget(self.f_paid)
        self.shared_note = label("", "dim")
        v.addWidget(self.shared_note)
        v.addStretch()
        self.key_msg = label("", "err")
        self.key_msg.hide()
        outer.addWidget(self.key_msg)
        self.add_btn = button("Test and add", self._add_key, "main")
        outer.addWidget(self.add_btn)
        return page

    def show_add(self):
        self.f_key.clear()
        self._choose("google")
        self._go(ADD_KEY)
        self.pages.currentWidget().scroll.verticalScrollBar().setValue(0)

    def _leave_add(self):
        self.f_key.clear()
        if self.app.settings["keys"]:
            self._list_keys()
        else:
            self._leave_keys()

    def _choose(self, platform):
        if platform not in self.choices:
            self.f_platform.setCurrentIndex(self.f_platform.findData(platform))
            platform = ""
        self.choices[platform].setChecked(True)
        self._platform_changed()

    def _platform(self):
        return next((p for p, b in self.choices.items() if p and b.isChecked()), None) or self.f_platform.currentData()

    def _platform_changed(self):
        platform = self._platform()
        self.f_platform.setVisible(self.choices[""].isChecked())
        self.platform_note.setText(ai.platform_note(platform))
        self.site_btn.setText(f"Open {ai.PLATFORMS[platform]['name']}")
        self.f_paid.setVisible(platform != "google")
        self.f_paid.setChecked(False)
        have = any(k["platform"] == platform for k in self.app.settings["keys"])
        self.shared_note.setText(ai.SHARED.get(platform, "You already have a key here. Keys from one account usually "
                                                         "share the same limit.") if have else "")
        self.shared_note.setVisible(have)
        self._message("")

    def _key_typed(self, text):
        """Some keys show where they come from, so choose that platform."""
        self._message("")
        platform = next((p for start, p in self.PREFIXES.items() if text.strip().startswith(start)), None)
        if platform and platform != self._platform():
            self._choose(platform)

    def _paste_key(self):
        self.f_key.setText(QGuiApplication.clipboard().text().strip()[:500])

    def _add_key(self):
        key, platform = self.f_key.text().strip(), self._platform()
        if not self.add_btn.isEnabled():
            return
        if not key or any(ch.isspace() for ch in key):
            self._message("That does not look like a key. Copy it again." if key else "Paste a key first.")
            return
        self._message("")
        self.add_btn.setEnabled(False)
        self.add_btn.setText("Testing the key")
        self.app.add_key(platform, key, self.f_paid.isChecked() and platform != "google")

    def _videos_folder(self):
        core.KEPT.mkdir(parents=True, exist_ok=True)
        os.startfile(core.KEPT)

    def _open_log(self):
        log = core.DATA / "log.txt"
        core.DATA.mkdir(parents=True, exist_ok=True)
        log.touch()
        os.startfile(log)

    def _new_version(self):
        if self.app.update:
            self.app.install_update()
            return
        self.version_btn.setEnabled(False)
        self.version_btn.setText("Checking")
        threading.Thread(target=self.app.look_for_update, daemon=True).start()

    def show_update(self, text=""):
        """After looking for a new version, or when the settings open."""
        self.version_btn.setEnabled(True)
        self.version_btn.setText(f"Update to {self.app.update[0]}" if self.app.update else
                                 text or "Check for a new version")

    def _update_downloader(self):
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Updating")
        self.app.update_downloader()

    def _updated(self, text):
        self.update_btn.setEnabled(True)
        self.update_btn.setText(text)
        self.about.setText(f"ReelSense {core.VERSION}, downloader {self.app.downloader}")

    # ----- extension guide -----
    def _guide_page(self):
        page, v, _ = self._page("Set up the extension", self._leave_guide)
        v.addWidget(label("Instagram and Messenger hide reel links on their websites. A small extension lets "
                          "ReelSense see them, and puts a Summarize button on reels you watch in the browser. It sends "
                          "reel links to this PC only, and you set it up once."))

        def copy(what, text):
            QGuiApplication.clipboard().setText(text)
            what.setText("Copied")
            QTimer.singleShot(1500, lambda: what.setText(what.property("text0")))
        steps = (
            ("1. Open the extensions page", "Paste this in the address bar of Chrome or Edge.",
             "Copy chrome://extensions", "chrome://extensions"),
            ("2. Turn on Developer mode", "The switch is on that page, top right in Chrome. Leave it on, or the browser "
             "turns the extension off.", "", ""),
            ("3. Click Load unpacked", "Paste this folder into the window that opens, then choose Select Folder.",
             "Copy folder address", str(core.BASE / "extension")),
            ("4. Open Instagram or Messenger", "The line below turns green when it works.", "", ""))
        for title, text, what, value in steps:
            v.addSpacing(8)
            v.addWidget(label(title, "h2"))
            v.addWidget(label(text, "dim"))
            if what:
                b = button(what, lambda: None, "soft")
                b.setProperty("text0", what)
                b.clicked.connect(lambda _=False, b=b, t=value: copy(b, t))
                v.addWidget(b)
        v.addSpacing(10)
        self.guide_state = label("", "dim")
        v.addWidget(self.guide_state)
        v.addStretch()
        return page

    def show_guide(self):
        self.came_from = self.pages.currentIndex()
        self.refresh_status()
        self._go(GUIDE)

    def _leave_guide(self):
        if self.came_from == SETTINGS_PAGE:
            self.show_settings()
        else:
            self._go(LIST)
            self.render_list()

    # ----- welcome -----
    def _welcome_page(self):
        page, v, outer = self._page()
        icon = QLabel()
        icon.setPixmap(logo_pixmap(44))
        v.addWidget(icon)
        v.addSpacing(4)
        v.addWidget(label("Know which reels are worth your time", "big"))
        v.addWidget(label("Open a chat and ReelSense finds the reels your friends sent. Pick some, and it watches "
                          "them for you and tells you what to watch or skip."))
        v.addSpacing(10)
        v.addWidget(label("What do you enjoy?", "h2"))
        box = QWidget(objectName="body")
        self.w_flow = Flow()
        box.setLayout(self.w_flow)
        v.addWidget(box)
        v.addSpacing(10)
        v.addWidget(label("Your free Google key", "h2"))
        v.addWidget(label("Sign in with Google, choose Create API key, then paste it here. No card needed.", "dim"))
        self.w_key = QLineEdit(echoMode=QLineEdit.Password, placeholderText="Paste your key")
        self.w_key.setAccessibleName("Google Gemini key")
        v.addWidget(self.w_key)
        v.addWidget(button("Get a free key from Google", lambda: webbrowser.open(GOOGLE_KEY), "link"), 0, Qt.AlignLeft)
        self.w_msg = label("", "err")
        self.w_msg.hide()
        v.addWidget(self.w_msg)
        v.addStretch()
        self.w_go = button("Get started", self._welcome_done, "main")
        outer.addWidget(self.w_go)
        outer.addWidget(button("Skip for now", self._welcome_skip))
        return page

    def show_welcome(self):
        self._topics(self.w_flow)
        self._go(WELCOME)

    def _welcome_done(self):
        key = self.w_key.text().strip()
        if not key:
            self._message("Paste your key first, or skip for now.")
            return
        self.app.save(welcomed=True)
        self.w_go.setEnabled(False)
        self.w_go.setText("Checking your key")
        self.app.add_key("google", key)

    def _welcome_skip(self):
        self.app.save(welcomed=True)
        self._go(LIST)
        self.render_list()

    # ----- opening and closing -----
    def place(self, geo, spot):
        """Show at geo; the first time, grow out of the tab at spot."""
        if self.shown and geo == self.home:
            return
        self.home, self.spot = geo, spot
        self.setGeometry(geo)
        if not self.shown:
            self.shown = True
            self.show()
            self._move(1.0, 260)

    def vanish(self):
        if self.shown:
            self.shown = False
            self._move(0.0, 220)

    def _move(self, end, ms):
        on = wt.BOOL(True)  # Windows setting: Accessibility > Visual effects > Animation effects
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        self.moving = True
        self.fade.stop()
        self.veil.setEnabled(True)
        self.veil.setOpacity(0)
        self.grow.stop()
        self.grow.setStartValue(float(self.grown))
        self.grow.setEndValue(end)
        self.grow.setEasingCurve(QEasingCurve.OutQuart)
        self.grow.setDuration(ms if on.value else 1)
        self.grow.start()

    def _growing(self, value):
        self.grown = value
        self.update()

    def _grow_done(self):
        self.moving = False
        if self.stale:
            self.stale = False
            self.render_list()
        if self.shown:
            self.fade.setStartValue(0.0)
            self.fade.start()
            self.update()
        else:
            self.hide()

    def keyPressEvent(self, e):
        on_list = self.pages.currentIndex() == LIST
        if e.key() == Qt.Key_Escape:
            if on_list and not self.search.isHidden():
                self._clear_search()
            else:
                self.app.close_card()
        elif on_list and e.key() == Qt.Key_F and e.modifiers() & Qt.ControlModifier:
            self.toggle_search(True)
