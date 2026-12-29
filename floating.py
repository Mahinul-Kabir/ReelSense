"""The small button next to a reel link in a chat app, and the bubble with its summary."""
from PySide6.QtCore import QEasingCurve, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from chat_reader import BUTTON_SIZE
from widgets import CLOSE, DARK, GREEN, LIGHT, Floating, icon_button, is_dark, label, paint_logo, style

SIZE, WIDE = BUTTON_SIZE, 200
COLOUR = {"Watch": "yes", "Maybe": "mid", "Skip": "no"}
BUSY = ("queued", "downloading", "summarizing")


class ReelButton(Floating):
    """A round button that shows its words when the pointer is on it, or when it has something to say."""
    clicked = Signal()

    def __init__(self, url):
        super().__init__()
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus)  # a click must not take the cursor out of the chat
        self.setCursor(Qt.PointingHandCursor)
        self.url, self.state, self.text, self.turn = url, {"status": "new"}, "Summarize", 0
        self.spot, self.leftwards, self.wide, self.over, self.asked = QRect(), False, float(SIZE), False, False
        self.font_ = QFont("Segoe UI")
        self.font_.setPixelSize(13)
        self.font_.setWeight(QFont.DemiBold)
        self.grow = QVariantAnimation(self)
        self.grow.setDuration(130)
        self.grow.setEasingCurve(QEasingCurve.OutCubic)
        self.grow.valueChanged.connect(self._grown)
        self.spin = QTimer(self, interval=40, timeout=self._spin)
        self.wanted, self.shade = False, 0.0  # shade: 0 invisible, 1 fully there
        self.fade = QVariantAnimation(self)
        self.fade.valueChanged.connect(self._faded)
        self.fade.finished.connect(lambda: self.wanted or QWidget.hide(self))
        self.setAccessibleName("ReelSense: Summarize")

    def put(self, spot, leftwards):
        """spot: where the round part goes. leftwards: the words open to the left, as the right has no room."""
        self.spot, self.leftwards = QRect(spot), leftwards
        self._grown(self.wide)
        if not self.wanted:
            self.wanted = True
            self.show()
            self._fade_to(1.0, 140)

    def leave(self):
        if self.wanted:
            self.wanted = self.over = False
            self._resize()
            self._fade_to(0.0, 90)

    def _fade_to(self, shade, ms):
        self.fade.stop()
        self.fade.setStartValue(self.shade)
        self.fade.setEndValue(shade)
        self.fade.setDuration(ms)
        self.fade.start()

    def _faded(self, shade):
        self.shade = shade
        self.update()

    def set_state(self, state):
        if state == self.state:
            return
        self.state, status = state, state["status"]
        self.text = (state.get("text") or "Waiting its turn" if status in BUSY else
                     f"{state['verdict']} {state['score']}/10" if status == "done" else
                     "Try again" if status == "error" else "Summarize")
        self.setAccessibleName("ReelSense: " + self.text)
        self.spin.start() if status in BUSY else self.spin.stop()
        self._resize()
        self.update()

    def _resize(self):
        words = self.over or self.state["status"] != "new"
        width = min(SIZE + 12 + QFontMetrics(self.font_).horizontalAdvance(self.text), WIDE) if words else SIZE
        if self.grow.state() == QVariantAnimation.Running and self.grow.endValue() == float(width):
            return
        self.grow.stop()
        self.grow.setStartValue(float(self.wide))
        self.grow.setEndValue(float(width))
        self.grow.start()

    def _grown(self, width):
        self.wide = width
        w = round(width)
        self.setGeometry(self.spot.right() + 1 - w if self.leftwards else self.spot.left(), self.spot.top(), w, SIZE)
        self.update()

    def _spin(self):
        self.turn = (self.turn + 14) % 360
        self.update()

    def enterEvent(self, _):
        self.over = True
        self._resize()

    def leaveEvent(self, _):
        self.over = False
        self._resize()

    def mouseReleaseEvent(self, e):
        if self.wanted and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        c, p = DARK if is_dark() else LIGHT, QPainter(self)
        p.setOpacity(self.shade)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(QColor(c["soft"] if self.over else c["bg"]))
        p.drawRoundedRect(QRectF(.5, .5, self.width() - 1, SIZE - 1), SIZE / 2 - .5, SIZE / 2 - .5)
        if self.state["status"] in BUSY:
            ring = QRectF(7, 7, SIZE - 14, SIZE - 14)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(c["line"]), 3))
            p.drawEllipse(ring)
            p.setPen(QPen(QColor(GREEN), 3, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, -self.turn * 16, 100 * 16)
        else:
            paint_logo(p, 5, 5, SIZE - 10)
        if self.width() > SIZE + 8:
            p.setFont(self.font_)
            p.setPen(QColor(c[COLOUR.get(self.state.get("verdict"), "no" if self.state["status"] == "error" else "fg")]))
            room = QRect(SIZE, 0, self.width() - SIZE - 10, SIZE)
            p.drawText(room, Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(self.font_).elidedText(self.text, Qt.ElideRight, WIDE - SIZE - 10))


class Bubble(Floating):
    """The summary, next to the button it belongs to."""
    W = 300

    def __init__(self):
        super().__init__()
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus)
        self.url = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 10, 10, 14)
        v.setSpacing(6)
        top = QHBoxLayout()
        self.head = label("", "h2", False)
        top.addWidget(self.head)
        top.addStretch()
        close = icon_button(CLOSE, "Close", self.shut)
        close.setFixedSize(26, 26)
        top.addWidget(close)
        v.addLayout(top)
        self.body, self.why = label(""), label("", "dim")
        for text in (self.body, self.why):
            text.setContentsMargins(0, 0, 6, 0)
            v.addWidget(text)

    def shut(self):
        self.url = ""
        self.hide()

    def tell(self, url, state, spot, screen):
        """Show a finished or failed summary beside spot, inside the screen."""
        self.url, done = url, state["status"] == "done"
        self.setStyleSheet(style(DARK if is_dark() else LIGHT))
        name = COLOUR[state["verdict"]] if done else "h2"
        if self.head.objectName() != name:
            self.head.setObjectName(name)
        self.head.setText(f"{state['verdict']} {state['score']}/10" if done else "Could not summarize it")
        self.body.setText(state["summary"] if done else state.get("error", "Something went wrong"))
        self.why.setText(state.get("reason", ""))
        self.why.setVisible(bool(state.get("reason")))
        self.setFixedWidth(self.W)
        height = self.layout().totalHeightForWidth(self.W)
        x = min(max(spot.left(), screen.left() + 8), screen.right() - self.W - 8)
        y = spot.bottom() + 6
        if y + height > screen.bottom() - 8:  # no room below: go above
            y = max(spot.top() - 6 - height, screen.top() + 8)
        self.setGeometry(x, y, self.W, height)
        self.show()

    def paintEvent(self, _):
        c, p = DARK if is_dark() else LIGHT, QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(QColor(c["bg"]))
        p.drawRoundedRect(QRectF(.5, .5, self.width() - 1, self.height() - 1), 14, 14)


def arrange(places, area):
    """Where the buttons go: [(url, QRect, opens leftwards)], without two on top of each other.
    places: the same, as wished for."""
    out = []
    for url, r, leftwards in sorted(places, key=lambda p: p[1].top()):
        y = r.top()
        for _, other, _ in out:  # links right below each other
            if abs(other.left() - r.left()) < SIZE and other.top() - SIZE < y < other.bottom() + 3:
                y = other.bottom() + 3
        if y + SIZE <= area.bottom():
            out.append((url, QRect(r.left(), y, SIZE, SIZE), leftwards))
    return out
