"""A picture of a torrent's peers: they sit around the torrent, and data flows in from those that send.

It is drawn with Lively motion on; with it off the same picture is still (peers on the ring, no flow)."""

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.base import tr
from ui.toolkit import motion
from ui.toolkit.kit_base import color, pal, theme_signal


class SwarmView(QWidget):
    peerClicked = Signal(int)  # the row of the peer that was clicked

    MAX_PEERS = 48

    def __init__(self, parent=None):
        super().__init__(parent)
        self._peers: list[dict] = []
        self._phase = 0.0
        self._spots: list[QPointF] = []
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setAccessibleName(tr("Swarm view", "Torrents"))
        theme_signal().connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(420, 190)

    def set_peers(self, peers: list[dict]) -> None:
        self._peers = list(peers)[: self.MAX_PEERS]
        flowing = sum(1 for p in self._peers if p.get("down_rate", 0) > 0)
        self.setAccessibleDescription(
            tr("{n} peers, {m} sending data.", "Torrents").format(n=len(self._peers), m=flowing)
        )
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        want = motion.lively() and self.isVisible() and any(p.get("down_rate", 0) > 0 for p in self._peers)
        if want != self._timer.isActive():
            self._timer.start() if want else self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.02) % 1.0
        self.update()

    def _layout(self) -> tuple[QPointF, float, list[QPointF]]:
        centre = QPointF(self.width() / 2, self.height() / 2)
        ring = max(30.0, min(self.width() / 2, self.height() / 2) - 18)
        n = max(1, len(self._peers))
        spots = [
            QPointF(
                centre.x() + ring * 1.5 * math.cos(-math.pi / 2 + 2 * math.pi * i / n),
                centre.y() + ring * math.sin(-math.pi / 2 + 2 * math.pi * i / n),
            )
            for i in range(len(self._peers))
        ]
        return centre, ring, spots

    def mousePressEvent(self, event) -> None:  # noqa: N802
        _c, _r, spots = self._layout()
        pos = event.position()
        for i, spot in enumerate(spots):
            if math.hypot(spot.x() - pos.x(), spot.y() - pos.y()) <= 12:
                self.peerClicked.emit(i)
                return

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre, _ring, spots = self._layout()
        fast = max((q.get("down_rate", 0) for q in self._peers), default=0) or 1
        for peer, spot in zip(self._peers, spots, strict=False):
            rate = peer.get("down_rate", 0)
            p.setPen(QPen(color(palette["fg"], 0.12 + (0.25 if rate > 0 else 0.0)), 1))
            p.drawLine(centre, spot)
            if rate > 0 and motion.lively():
                t = (self._phase + (hash(peer.get("address", "")) % 100) / 100) % 1.0
                at = QPointF(spot.x() + (centre.x() - spot.x()) * t, spot.y() + (centre.y() - spot.y()) * t)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color(palette["accent"]))
                p.drawEllipse(at, 2.5, 2.5)
        p.setPen(Qt.PenStyle.NoPen)
        for peer, spot in zip(self._peers, spots, strict=False):
            rate = peer.get("down_rate", 0)
            done = max(0.0, min(1.0, peer.get("progress", 0) / 100))
            size = 5 + 5 * (rate / fast) ** 0.5
            p.setBrush(color(palette["accent"] if rate > 0 else palette["fg"], 1.0 if rate > 0 else 0.35))
            p.drawEllipse(spot, size, size)
            if done >= 0.999:  # a seed: a ring round the dot
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(color(palette["accent"]), 1.5))
                p.drawEllipse(spot, size + 3, size + 3)
                p.setPen(Qt.PenStyle.NoPen)
        pulse = 1.0 + (0.08 * math.sin(self._phase * 2 * math.pi) if motion.lively() else 0.0)
        r = 15 * pulse
        p.setBrush(color(palette["accent"], 0.25))
        p.drawEllipse(centre, r + 6, r + 6)
        p.setBrush(color(palette["accent"]))
        p.drawRoundedRect(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r), r * 0.55, r * 0.55)
        p.end()
