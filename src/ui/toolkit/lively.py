"""Lively motion: springy, shape-changing buttons and check boxes (the "Lively motion" setting, off by default).

One application-wide filter attaches a small helper to every push button that has a style variant and to every check
box. While the setting is off the helpers do nothing and Qt draws the widgets as usual. While it is on, they draw the
widget themselves:

* a button grows a little under the pointer, squeezes to a sharp-cornered shape while pressed, and a toggled-on button
  turns into a more rectangular, accent-coloured shape than its pill-shaped neighbours;
* a check box turns from an outlined square into a filled, rounder shape while the tick draws itself.

Every value follows a spring (`motion.Spring`), so a quick second click flows on from the first."""

import math
import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QGraphicsEffect,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QToolButton,
    QWidget,
)

from core.system import suppressed
from ui.toolkit import icons, motion
from ui.toolkit.kit_base import _app_closing, color, hue, pal, rounded, theme_signal

VARIANTS = ("accent", "tonal", "danger", "text")
REST_RADIUS = 20.0  # every button has the same corners, whatever its height (the style sheet uses the same number)
MARGIN = 3.0  # room for the hover growth inside the widget's own rectangle


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
        round(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def button_colours(variant: str, hovered: bool, palette: dict) -> tuple[QColor, QColor]:
    """(fill, text) of a push button at rest."""
    if variant == "accent":
        return color(palette["accent_hover"] if hovered else palette["accent"]), color(palette["accent_fg"])
    if variant == "danger":
        return color(palette.get("danger_hover", palette["danger"]) if hovered else palette["danger"]), color(
            palette["bg"]
        )
    if variant == "text":
        return (color(palette["secondary_container"], 0.5 if hovered else 0.0)), color(palette["accent"])
    if variant == "icon":
        return (color(palette["secondary_container"], 0.6 if hovered else 0.0)), color(palette["fg"])
    return color(palette["secondary_container"] if hovered else palette["surface_container_highest"]), color(
        palette["fg"]
    )


class _Morph(QObject):
    """The springs of one widget, and its drawing while Lively motion is on."""

    def __init__(self, widget: QAbstractButton):
        super().__init__(widget)
        self._w = weakref.ref(widget)
        update = widget.update
        self.hover = motion.Spring(self, 0.0, update, always=True)
        self.press = motion.Spring(self, 0.0, update, always=True)
        self.on = motion.Spring(self, 1.0 if widget.isChecked() else 0.0, update, always=True)
        widget.installEventFilter(self)
        widget.setProperty("morphing", True)
        widget.toggled.connect(self._toggled)
        theme_signal().connect(widget.update)

    def _release(self) -> None:
        if not _app_closing():
            try:
                self.press.to(0.0)
            except RuntimeError:  # the button was deleted meanwhile
                suppressed.note()

    def _toggled(self, checked: bool) -> None:
        self.on.to(1.0 if checked else 0.0)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if _app_closing():
            return False
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self.hover.to(1.0)
        elif kind == QEvent.Type.Leave:
            self.hover.to(0.0)
            self.press.to(0.0)
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.press.to(1.0)
        elif kind == QEvent.Type.MouseButtonRelease:
            QTimer.singleShot(110, self._release)  # a quick click still squares off visibly, then eases back
        elif kind == QEvent.Type.Hide:
            self.press.to(0.0)
        elif kind == QEvent.Type.Paint and (obj.isEnabled() or isinstance(obj, (QPushButton, QToolButton))):
            if isinstance(obj, QCheckBox):
                self._paint_check(obj)
                return True
            if isinstance(obj, (QPushButton, QToolButton)):
                self._paint_button(obj)
                return True
        return False

    # -- push button -------------------------------------------------------------------------------------------

    def _paint_button(self, w: QAbstractButton) -> None:
        palette = pal()
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        variant = str(w.property("variant") or "tonal")
        on = max(0.0, self.on.value)
        press = max(0.0, self.press.value)
        hover = max(0.0, min(1.0, self.hover.value))
        fill, ink = button_colours(variant, hover > 0.5, palette)
        if w.isCheckable() or w.property("active"):
            accent_fill, accent_ink = color(palette["accent"]), color(palette["accent_fg"])
            fill, ink = _mix(fill, accent_fill, on), _mix(ink, accent_ink, on)
        centre = QPointF(w.width() / 2, w.height() / 2)
        p.translate(centre)
        scale = 1 + hover * 0.03 - press * 0.07 if motion.alive() else 1.0
        p.scale(scale, scale)
        p.translate(-centre)
        grow = MARGIN * max(0.0, min(1.0, on)) if (w.isCheckable() or w.property("active")) else 0.0
        face = QRectF(w.rect()).adjusted(MARGIN - grow, MARGIN, -(MARGIN - grow), -MARGIN)
        # The prototype's pill: a full pill at rest, 10 px squarer when on, another 10 px squarer while pressed.
        radius = max(5.0, min(REST_RADIUS, face.height() / 2) - 8.0 * min(on, 1.3) - 11.0 * min(press, 1.3))
        if not w.isEnabled():  # faded, same shape
            fill.setAlphaF(fill.alphaF() * 0.5)
            ink.setAlphaF(0.38)
        p.fillPath(rounded(face, radius), fill)
        self._paint_content(p, w, face, ink)
        p.end()

    @staticmethod
    def _paint_content(p: QPainter, w: QAbstractButton, face: QRectF, ink: QColor) -> None:
        p.setFont(w.font())
        metrics = p.fontMetrics()
        text = w.text().replace("&", "")
        icon = w.icon()
        icon_size = 18 if not icon.isNull() and text else 20
        gap = 8 if text and not icon.isNull() else 0
        text_w = metrics.horizontalAdvance(text) if text else 0
        total = (icon_size if not icon.isNull() else 0) + gap + text_w
        x = face.center().x() - total / 2
        if not icon.isNull():
            pix = icon.pixmap(icon_size, icon_size)
            p.drawPixmap(QPointF(x, face.center().y() - icon_size / 2), pix)
            x += icon_size + gap
        if text:
            p.setPen(ink)
            p.drawText(
                QRectF(x, face.top(), text_w + 2, face.height()),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                text,
            )

    # -- check box ---------------------------------------------------------------------------------------------

    def _paint_check(self, w: QCheckBox) -> None:
        palette = pal()
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if motion.alive():  # the whole row (label and box) rises under the pointer and squeezes when pressed
            row = 1 + max(0.0, self.hover.value) * 0.03 - max(0.0, self.press.value) * 0.07
            middle = QPointF(w.width() / 2, w.height() / 2)
            p.translate(middle)
            p.scale(row, row)
            p.translate(-middle)
        size = 22.0
        indicator = QRectF(2, (w.height() - size) / 2, size, size)
        p.setFont(w.font())
        p.setPen(color(palette["fg"]))
        label = QRectF(indicator.right() + 8, 0, max(0.0, w.width() - indicator.right() - 8), w.height())
        p.drawText(label, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), w.text().replace("&", ""))
        s = self.on.value
        t = max(0.0, min(1.0, s))
        centre = indicator.center()
        p.save()
        p.translate(centre)
        p.rotate(math.degrees(-0.5 * math.sin(t * math.pi)))  # tilts while changing, upright at rest
        pop = (
            1 + (s - t) * 0.8 + math.sin(t * math.pi) * 0.25 + max(0.0, self.hover.value) * 0.05
            if motion.alive()
            else 1.0
        )
        p.scale(pop, pop)
        box = QRectF(-size / 2 + 1.5, -size / 2 + 1.5, size - 3, size - 3)
        radius = box.height() * (0.25 + 0.3 * t)
        off = color(palette.get("outline", palette["muted"]))
        on_colour = color(hue(w.text().replace("&", "")) or palette["accent"])
        edge = _mix(off, on_colour, t)
        if t > 0.5:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(edge)
        else:
            p.setPen(QPen(edge, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box, radius, radius)
        if t <= 0.02:  # the prototype leaves the tick's first point behind as a small dot in an empty box
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(off)
            p.drawEllipse(QPointF(box.left() + 5 * box.width() / 20, box.top() + 10.5 * box.width() / 20), 1.8, 1.8)
        if t > 0.02:
            unit = box.width() / 20
            tick = QPainterPath()
            tick.moveTo(box.left() + 5 * unit, box.top() + 10.5 * unit)
            tick.lineTo(box.left() + 8.8 * unit, box.top() + 14.2 * unit)
            tick.lineTo(box.left() + 15.5 * unit, box.top() + 6.5 * unit)
            shown = QPainterPath()
            shown.moveTo(tick.pointAtPercent(0))
            steps = max(2, int(t * 24))
            for i in range(1, steps + 1):
                shown.lineTo(tick.pointAtPercent(t * i / steps))
            pen = QPen(QColor(Qt.GlobalColor.white), max(2.0, size * 0.13))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(shown)
        p.restore()
        p.end()


class _SliderMorph(QObject):
    """A horizontal slider drawn with a pill track and a thumb that grows while it is held."""

    def __init__(self, slider: QSlider):
        super().__init__(slider)
        self._w = weakref.ref(slider)
        self.grow = motion.Spring(self, 0.0, slider.update)
        slider.installEventFilter(self)
        theme_signal().connect(slider.update)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if _app_closing():
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            self.grow.to(1.0)
        elif kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.Hide, QEvent.Type.Leave) and not obj.isSliderDown():
            self.grow.to(0.0)
        elif kind == QEvent.Type.Enter:
            self.grow.to(0.35)
        elif kind == QEvent.Type.Paint and obj.isEnabled() and obj.orientation() == Qt.Orientation.Horizontal:
            self._paint(obj)
            return True
        return False

    def _paint(self, w: QSlider) -> None:
        palette = pal()
        p = QPainter(w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        grow = max(0.0, self.grow.value)
        span = max(1, w.maximum() - w.minimum())
        fraction = (w.value() - w.minimum()) / span
        left, right = 12.0, w.width() - 12.0
        x = left + (right - left) * fraction
        cy = w.height() / 2
        track = 8.0  # the chosen part is thick, the rest a thin line, as in the prototype
        thin = 4.0
        p.setPen(Qt.PenStyle.NoPen)
        p.fillPath(
            rounded(QRectF(left - 4, cy - thin / 2, right - left + 8, thin), thin / 2),
            color(palette["secondary_container"]),
        )
        p.fillPath(
            rounded(QRectF(left - 4, cy - track / 2, max(track, x - left + 4), track), track / 2),
            color(palette["accent"]),
        )
        radius = 9 + grow * 4
        p.setBrush(color(palette["accent"], 0.18 * min(grow, 1.0)))
        p.drawEllipse(QPointF(x, cy), radius + 6, radius + 6)
        p.setBrush(color(palette["accent"]))
        p.drawEllipse(QPointF(x, cy), radius, radius)
        p.end()


class LivelyEffects(QObject):
    """Application-wide filter that attaches a `_Morph` to variant buttons and check boxes when first shown."""

    _instance: "LivelyEffects | None" = None

    @classmethod
    def install(cls, app) -> "LivelyEffects":
        if cls._instance is None:
            cls._instance = cls(app)
            app.installEventFilter(cls._instance)
        return cls._instance

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            if event.type() == QEvent.Type.Show and not _app_closing():
                if isinstance(obj, (QPushButton, QToolButton)) and obj.focusPolicy() == Qt.FocusPolicy.StrongFocus:
                    # A click must not leave the button looking selected: only the keyboard (Tab) focuses buttons.
                    obj.setFocusPolicy(Qt.FocusPolicy.TabFocus)
                if isinstance(obj, QSlider):
                    if obj.findChild(_SliderMorph, options=Qt.FindChildOption.FindDirectChildrenOnly) is None:
                        _SliderMorph(obj)
                elif (
                    self._wanted(obj)
                    and obj.findChild(_Morph, options=Qt.FindChildOption.FindDirectChildrenOnly) is None
                ):
                    _Morph(obj)
        except RuntimeError:
            pass  # widget deleted underneath us
        return False

    @staticmethod
    def _wanted(obj) -> bool:
        if isinstance(obj, QCheckBox):
            return obj.property("morph") is not False
        if type(obj) is QToolButton:  # exactly this class: subclasses paint themselves
            return (
                obj.property("morph") is not False
                and obj.menu() is None
                and obj.popupMode() != QToolButton.ToolButtonPopupMode.MenuButtonPopup
                and not obj.autoRaise()
                and obj.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonTextUnderIcon
                and (obj.text() or not obj.icon().isNull())
            )
        if isinstance(obj, QPushButton):
            return obj.property("morph") is not False and not obj.isFlat() and obj.menu() is None
        return False


class _Slide(QGraphicsEffect):
    """Draws its widget a little lower and see-through, by `value` (0 to 1; a spring overshoots past 1)."""

    RISE = 28

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self.value = 0.0

    def draw(self, painter: QPainter) -> None:
        pixmap = self.sourcePixmap(
            Qt.CoordinateSystem.LogicalCoordinates, QPoint(), QGraphicsEffect.PixmapPadMode.NoPad
        )
        offset = self.sourceBoundingRect(Qt.CoordinateSystem.LogicalCoordinates).topLeft().toPoint()
        if pixmap.isNull():
            return
        painter.setOpacity(max(0.0, min(1.0, self.value)))
        painter.drawPixmap(offset + QPoint(0, round((1 - self.value) * self.RISE)), pixmap)


def play_entrance(widget: QWidget, delay_ms: int = 0) -> None:
    """A page or card that was just shown slides up into place with a small bounce, after `delay_ms`. Nothing
    happens with motion off."""
    if not motion.lively() or widget is None or not widget.isVisibleTo(widget.window()):
        return
    old = widget.graphicsEffect()
    if old is not None and not isinstance(old, _Slide):
        return  # the page already has its own effect: leave it alone
    effect = _Slide(widget)
    spring = motion.Spring(effect, 0.0)

    def moved() -> None:
        effect.value = spring.value
        effect.update()
        if not spring.running:
            try:
                widget.setGraphicsEffect(None)
            except RuntimeError:
                pass  # the page was deleted meanwhile

    spring._on_value = moved
    widget.setGraphicsEffect(effect)
    if delay_ms <= 0:
        spring.to(1.0)
        return

    def start() -> None:
        try:
            spring.to(1.0)
        except RuntimeError:
            pass  # deleted during the delay

    QTimer.singleShot(delay_ms, start)


class SearchPill(QObject):
    """With Lively motion on, a filter box rests as a round search button and stretches into the field when it
    gets the focus or has text; with it off the box is left exactly as built."""

    CLOSED = 44
    OPEN = 240

    def __init__(self, edit: QLineEdit):
        super().__init__(edit)
        self._edit = edit
        self._normal_min = edit.minimumWidth()
        self._normal_max = edit.maximumWidth()
        self._placeholder = edit.placeholderText()
        self._icon = QLabel(edit)  # drawn by hand: a line edit's own action icon is too small to centre
        self._icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._icon.setFixedSize(22, 22)
        self._paint_icon()
        theme_signal().connect(self._paint_icon)
        self._spring = motion.Spring(self, 1.0, self._apply)
        edit.installEventFilter(self)
        edit.textChanged.connect(self._retarget)
        motion.on_lively_changed(self._lively_changed)
        self._lively_changed()

    def _paint_icon(self) -> None:
        self._icon.setPixmap(icons.icon("search", pal()["fg"]).pixmap(22, 22))
        self._place_icon()

    def _place_icon(self) -> None:
        t = max(0.0, min(1.0, self._spring.value)) if motion.lively() else 1.0
        centred = (self._edit.width() - 22) / 2
        self._icon.move(round(centred + t * (12 - centred)), (self._edit.height() - 22) // 2)

    def _wanted_open(self) -> bool:
        return self._edit.hasFocus() or bool(self._edit.text())

    def _lively_changed(self) -> None:
        self._icon.setVisible(motion.lively())
        self._edit.setTextMargins(0, 0, 0, 0)
        if motion.lively():
            self._spring.jump(1.0 if self._wanted_open() else 0.0)
        else:
            self._edit.setMinimumWidth(self._normal_min)
            self._edit.setMaximumWidth(self._normal_max)
            self._edit.setPlaceholderText(self._placeholder)

    def _retarget(self, *_args) -> None:
        if motion.lively():
            self._spring.to(1.0 if self._wanted_open() else 0.0)

    def _apply(self) -> None:
        if not motion.lively():
            return
        t = max(0.0, self._spring.value)
        width = round(self.CLOSED + t * (self.OPEN - self.CLOSED))
        self._edit.setMinimumWidth(width)
        self._edit.setMaximumWidth(width)
        self._edit.setPlaceholderText(self._placeholder if t > 0.6 else "")
        self._edit.setTextMargins(round(26 * min(t, 1.0)), 0, 0, 0)
        self._place_icon()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._retarget()
        elif event.type() == QEvent.Type.Resize:
            self._place_icon()
        return False

    def width_now(self) -> int:
        return self._edit.maximumWidth()


STATUS_TINT = {
    "downloading": "accent",
    "done": "success",
    "failed": "danger",
    "canceled": "warning",
    "paused": "warning",
}


def lively_qss() -> str:
    """Stylesheet that hands the card background to the card's own painting (ui/queue_view/lists_queue_cards.py)."""
    if not motion.lively():
        return ""
    states = ("", ":hover", '[selected="true"]') + tuple(f'[status="{s}"]' for s in STATUS_TINT)
    selectors = ",\n".join(f'QFrame[queueCard="true"]{state}' for state in states)
    return f"\n/* lively motion: cards paint themselves */\n{selectors} {{ background: transparent; border: none; }}\n"


def card_shape(hover: float, opened: float, height: float) -> float:
    """Corner radius of a queue card: grows with the pointer and when selected, never past a pill."""
    return max(10.0, min(height / 2.0, 22.0 + opened * 18.0 + hover * 6.0))


def card_fill(status: str, hover: float, opened: float, palette: dict, tint: QColor | None = None) -> QColor:
    """The card colour: the status colour washes over the surface a little more when hovered or selected."""
    base = color(palette["surface_container"])
    if tint is not None:
        return _mix(base, tint, 0.08 + 0.08 * hover + 0.1 * opened)
    if status in STATUS_TINT:
        return _mix(base, color(palette[STATUS_TINT[status]]), 0.07 + 0.07 * hover + 0.08 * opened)
    return _mix(base, color(palette["accent"]), 0.05 * hover + 0.1 * opened)


__all__ = ["LivelyEffects", "button_colours", "card_fill", "card_shape", "lively_qss", "play_entrance", "SearchPill"]
