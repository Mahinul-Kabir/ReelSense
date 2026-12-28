"""Look of ReelSense: colours, style sheet, small widgets and the edge tab."""
import ctypes.wintypes as wt

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPalette, QPen, QPixmap,
                           QPolygonF)
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout,
                               QWidget)

import chat_reader

GREEN, GREEN2 = "#12a37a", "#0b7d6e"
LIGHT = dict(bg="#ffffff", soft="#f4f6f8", line="#e3e7ec", fg="#15202b", dim="#5c6875",
             pick="#e9f7f2", yes="#0b7d5c", yes_bg="#ddf5ec", mid="#8a5a00", mid_bg="#fdf0d3",
             no="#a33a34", no_bg="#fbe4e2")
DARK = dict(bg="#1b1e24", soft="#262a32", line="#343a44", fg="#eef1f5", dim="#9aa5b3",
            pick="#1d3a34", yes="#6fe0b8", yes_bg="#17443a", mid="#f2c76a", mid_bg="#46381a",
            no="#f29a94", no_bg="#4a2726")
# Symbols from the icon font that comes with Windows
SETTINGS, CLOSE, BACK, SEARCH, MORE, LIKE, DISLIKE, UP, DOWN = "\ue713", "\ue711", "\ue72b", "\ue721", "\ue712", "\ue8e1", "\ue8e0", "\ue70e", "\ue70d"


def is_dark():
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def style(c):
    return f"""
    * {{ font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 13px; color: {c['fg']}; }}
    QScrollArea, #body, QStackedWidget, #page {{ background: transparent; border: none; }}
    QLabel {{ background: transparent; }}
    #h1 {{ font-size: 16px; font-weight: 600; }}
    #h2 {{ font-weight: 600; }}
    #dim {{ color: {c['dim']}; font-size: 12px; }}
    #err {{ color: {c['no']}; font-size: 12px; }}
    #reel {{ background: {c['soft']}; border: 1px solid transparent; border-radius: 12px; }}
    #reel:hover {{ border-color: {c['line']}; }}
    #reel[picked="true"] {{ background: {c['pick']}; border-color: {GREEN}; }}
    #yes, #mid, #no {{ border-radius: 9px; padding: 2px 9px; font-size: 12px; font-weight: 600; }}
    #yes {{ color: {c['yes']}; background: {c['yes_bg']}; }}
    #mid {{ color: {c['mid']}; background: {c['mid_bg']}; }}
    #no {{ color: {c['no']}; background: {c['no_bg']}; }}
    QPushButton {{ background: transparent; border: none; border-radius: 8px; padding: 6px 10px; }}
    QPushButton:hover {{ background: {c['line']}; }}
    QPushButton:focus {{ border: 1px solid {GREEN}; }}
    #link {{ color: {c['yes']}; padding: 3px 10px 3px 0; font-size: 12px;
        font-weight: 600; }}
    #link:hover {{ background: transparent; text-decoration: underline; }}
    #banner {{ background: {c['mid_bg']}; border-radius: 10px; }}
    #tip {{ background: {c['pick']}; border-radius: 10px; }}
    #toast {{ background: {c['fg']}; border-radius: 10px; }}
    #toast QLabel, #toast QPushButton {{ color: {c['bg']}; }}
    #toast QPushButton {{ font-weight: 600; }}
    #toast QPushButton:hover {{ background: transparent; text-decoration: underline; }}
    QProgressBar {{ background: {c['line']}; border: none; border-radius: 2px; }}
    QProgressBar::chunk {{ background: {GREEN}; border-radius: 2px; }}
    #tabs {{ background: {c['soft']}; border-radius: 10px; }}
    #tab {{ color: {c['dim']}; padding: 7px; font-weight: 600; }}
    #tab:checked {{ background: {c['bg']}; color: {c['fg']}; border: 1px solid {c['line']}; }}
    #main {{ background: {GREEN2}; color: white; font-weight: 600; padding: 11px; border-radius: 10px; }}
    #main:hover {{ background: {GREEN}; }}
    #main:disabled {{ background: {c['line']}; color: {c['dim']}; }}
    QLineEdit, QComboBox {{ background: {c['soft']}; border: 1px solid {c['line']};
        border-radius: 8px; padding: 8px; }}
    QLineEdit:focus, QComboBox:focus {{ border-color: {GREEN}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QAbstractItemView {{ background: {c['bg']}; border: 1px solid {c['line']}; }}
    QMenu {{ background: {c['bg']}; border: 1px solid {c['line']}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {c['soft']}; }}
    #icon {{ font-family: 'Segoe Fluent Icons', 'Segoe MDL2 Assets'; font-size: 15px; padding: 0;
        color: {c['dim']}; }}
    #icon:hover {{ color: {c['fg']}; }}
    #icon:checked {{ color: {c['yes']}; background: {c['yes_bg']}; }}
    #chip {{ background: {c['soft']}; color: {c['dim']}; border: 1px solid transparent;
        border-radius: 13px; padding: 4px 11px; font-size: 12px; font-weight: 600; }}
    #chip:hover {{ border-color: {c['line']}; color: {c['fg']}; }}
    #chip:checked {{ background: {c['yes_bg']}; color: {c['yes']}; }}
    #chip:focus {{ border-color: {GREEN}; }}
    #row {{ border-radius: 12px; }}
    #row:hover {{ background: transparent; }}
    #choice {{ background: {c['soft']}; border: 1px solid transparent; border-radius: 12px; }}
    #choice:hover {{ border-color: {c['line']}; }}
    #choice:checked {{ background: {c['pick']}; border-color: {GREEN}; }}
    #danger {{ color: {c['no']}; background: {c['no_bg']}; font-weight: 600; }}
    #sign {{ font-family: 'Segoe Fluent Icons', 'Segoe MDL2 Assets'; font-size: 11px; color: {c['dim']}; }}
    #soft {{ background: {c['soft']}; font-weight: 600; padding: 8px 12px; }}
    #big {{ font-size: 21px; font-weight: 600; }}
    #ok {{ color: {c['yes']}; font-size: 12px; }}
    #rule {{ background: {c['line']}; max-height: 1px; min-height: 1px; border: none; }}
    QToolTip {{ background: {c['bg']}; color: {c['fg']}; border: 1px solid {c['line']}; padding: 4px; }}
    QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 8px; }}
    QScrollBar:vertical {{ width: 8px; background: transparent; }}
    QScrollBar::handle:vertical {{ background: {c['line']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page
        {{ height: 0; background: transparent; }}
    """


def paint_logo(p, x, y, d, busy=False):
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(x, y, x + d, y + d)
    g.setColorAt(0, QColor("#e0a030" if busy else "#1cc293"))
    g.setColorAt(1, QColor("#b87410" if busy else GREEN2))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawEllipse(QRectF(x, y, d, d))
    p.setBrush(QColor("white"))
    p.drawPolygon(QPolygonF([QPointF(x + a * d, y + b * d)
                             for a, b in ((.40, .30), (.40, .70), (.73, .50))]))


def logo_pixmap(d):
    pm = QPixmap(d * 2, d * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_logo(p, 1, 1, d - 2)
    p.end()
    return pm


def label(text, name="", wrap=True):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)  # titles come from strangers; never treat them as HTML
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, slot, name=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.TabFocus)  # the focus ring is for the keyboard only
    b.clicked.connect(lambda: slot())
    return b


def icon_button(symbol, name, slot):
    b = button(symbol, slot, "icon")
    b.setFixedSize(32, 32)
    b.setToolTip(name)
    b.setAccessibleName(name)
    return b


def chip(text, on, slot):
    b = button(text, lambda: slot(b.isChecked()), "chip")
    b.setCheckable(True)
    b.setChecked(on)
    return b


class RowButton(QPushButton):
    """A wide button with a title, a line of text below it and optional extras: badge, right-hand text, sign."""

    def __init__(self, name, title, text, slot, kind="dim", badge=None, side="", sign=""):
        super().__init__()
        self.setObjectName(name)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(f"{title}. {text}")
        self.clicked.connect(lambda: slot())
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 9, 12, 9)
        h.setSpacing(10)
        if badge:
            mark = label(badge[0], badge[1], wrap=False)
            mark.setAlignment(Qt.AlignCenter)
            mark.setMinimumWidth(28)
            h.addWidget(mark)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(title, "h2", wrap=False))
        col.addWidget(label(text, kind, wrap=False))
        h.addLayout(col, 1)
        for words, look in ((side, "dim"), (sign, "sign")):
            if words:
                h.addWidget(label(words, look, wrap=False))
        for w in self.findChildren(QLabel):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)

    def sizeHint(self):
        return self.layout().sizeHint()

    minimumSizeHint = sizeHint


class Flow(QLayout):
    """Places widgets side by side and wraps to the next line, like words in a paragraph."""

    def __init__(self, gap=6):
        super().__init__()
        self.items, self.gap = [], gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, i):
        return self.items[i] if 0 <= i < len(self.items) else None

    def takeAt(self, i):
        return self.items.pop(i) if 0 <= i < len(self.items) else None

    def clear(self):
        while self.items:
            w = self.items.pop().widget()
            w.hide()  # deleting happens a moment later
            w.deleteLater()

    def _arrange(self, rect, move):
        x, y, row = rect.x(), rect.y(), 0
        for item in self.items:
            size = item.sizeHint()
            if x > rect.x() and x + size.width() > rect.right() + 1:
                x, y, row = rect.x(), y + row + self.gap, 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), size))
            x, row = x + size.width() + self.gap, max(row, size.height())
        return y + row - rect.y()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, True)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        return size


class Combo(QComboBox):
    """Drop-down that ignores the wheel, so scrolling the settings never changes a choice."""

    def wheelEvent(self, e):
        e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(self.palette().color(QPalette.PlaceholderText), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 18, self.height() / 2 - 2
        p.drawPolyline(QPolygonF([QPointF(x - 4, y), QPointF(x, y + 4), QPointF(x + 4, y)]))


class Check(QCheckBox):
    """Check box in the app's own green, drawn the same in light and dark."""

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, (self.height() - 18) / 2, 18, 18)
        dim = self.palette().color(QPalette.PlaceholderText)
        on = self.isChecked()
        p.setPen(QPen(QColor(GREEN) if on or self.hasFocus() else dim, 1.5))
        p.setBrush(QColor(GREEN) if on else Qt.NoBrush)
        p.drawRoundedRect(r, 5, 5)
        if on:
            p.setPen(QPen(QColor("white"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(r.x() + a, r.y() + b)
                                      for a, b in ((4.5, 9.5), (7.8, 12.6), (13.5, 6))]))
        if self.text():
            p.setPen(self.palette().color(QPalette.WindowText))
            p.drawText(QRectF(28, 0, self.width() - 28, self.height()), Qt.AlignVCenter, self.text())

    def sizeHint(self):
        w = self.fontMetrics().horizontalAdvance(self.text()) + 34 if self.text() else 20
        return QSize(w, 26 if self.text() else 20)

    minimumSizeHint = sizeHint

    def hitButton(self, pos):
        return self.rect().contains(pos)


class Floating(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)


class EdgeTab(Floating):
    """Slim tab that slides out when the pointer rests on the screen edge. Click opens the card."""
    clicked, dropped = Signal(), Signal(int)
    W, H = 34, 78

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Open ReelSense")
        self.count, self.busy, self.dragging, self._grab = 0, False, False, None
        self.wanted, self.out = False, 0.0  # out: 0 = behind the edge, 1 = fully visible
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(self._slid)
        self.slide.finished.connect(lambda: self.out > 0 or self.hide())

    def snap(self):
        """Disappear at once: the card takes over from exactly this spot."""
        self.wanted = False
        self._click_through(True)
        self.slide.stop()
        self.out = 0.0
        self.hide()

    def _slid(self, value):
        self.out = value
        self.update()

    def reveal(self, on, rest=0.0):
        """Slide fully out, or back to rest (the part left peeking)."""
        if on == self.wanted:
            return
        self.wanted = on
        self._click_through(not on)
        self.slide.stop()
        self.slide.setStartValue(float(self.out))
        self.slide.setEndValue(1.0 if on else float(rest))
        self.slide.setDuration(180 if on else 110)
        self.slide.start()
        if on:
            self.show()

    def peek(self, target):
        """Ease towards showing a sliver of the tab; called for every pointer check."""
        if self.wanted or self.slide.state() == QVariantAnimation.Running or target == self.out:
            return
        step = (target - self.out) * (0.16 if target > self.out else 0.4)
        self.out = target if abs(target - self.out) < 0.006 else self.out + step
        self.setVisible(self.out > 0)
        self.update()

    def _click_through(self, on):
        """While only peeking, clicks go to whatever is behind (such as a scroll bar)."""
        user32, hwnd = chat_reader.user32, wt.HWND(int(self.winId()))
        now = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, now | 0x20 if on else now & ~0x20)

    def set_state(self, count, busy):
        if (count, busy) != (self.count, self.busy):
            self.count, self.busy = count, busy
            self.update()

    def paintEvent(self, _):
        dark = is_dark()
        c = DARK if dark else LIGHT
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate((1 - self.out) * self.W, 0)  # moves inside its own window, so it never jumps
        # green edge while peeking, fading to a quiet border as the tab slides out
        k = max(0.0, 1 - self.out / 0.6)
        green, line = QColor("#1cc293" if dark else GREEN), QColor("#4a525e" if dark else "#cbd2da")
        edge = QColor(*(round(g * k + n * (1 - k)) for g, n in
                        zip(green.getRgb()[:3], line.getRgb()[:3])))
        p.setPen(QPen(edge, 1 + k))
        p.setBrush(QColor(c["bg"]))
        p.drawRoundedRect(QRectF(.5, .5, self.W + 14, self.H - 1), 13, 13)  # right side runs off-screen
        paint_logo(p, 8, 14 if self.count else 29, 20, self.busy)
        if self.count:
            f = QFont("Segoe UI")
            f.setPixelSize(11)
            f.setBold(True)
            p.setFont(f)
            r = QRectF(5, 44, 26, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#d6453d"))
            p.drawRoundedRect(r, 9, 9)
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignCenter, str(self.count) if self.count < 100 else "99+")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._grab, self.dragging = e.position().toPoint(), False

    def mouseMoveEvent(self, e):
        if self._grab is None:
            return
        if abs(e.position().y() - self._grab.y()) > 6:
            self.dragging = True
        if self.dragging:
            self.move(self.x(), e.globalPosition().toPoint().y() - self._grab.y())

    def mouseReleaseEvent(self, e):
        if self._grab is None:
            return
        moved, self._grab, self.dragging = self.dragging, None, False
        self.dropped.emit(self.y()) if moved else self.clicked.emit()
