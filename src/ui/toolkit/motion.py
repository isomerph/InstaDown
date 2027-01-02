"""Motion helpers: duration and easing tokens, plus a small value tween (split out of kit.py)."""

import os
import sys as _sys
import time
import weakref
from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QObject,
    QTimer,
    QVariantAnimation,
)

import core.base
from core.system import suppressed
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.


motion = _sys.modules[__name__]


# ============================================================================
# motion - Motion helpers: duration and easing tokens, plus a small value tween.
# ============================================================================

_CACHE_SECONDS = 2.0
_cached_reduced = False
_cached_at = -1e9


def reset_cache() -> None:
    """Forget the cached reduced-motion answer (used by tests)."""
    global _cached_at
    _cached_at = -1e9


def reduced() -> bool:
    """True when animation should be skipped. Cached for a couple of seconds so
    animations don't query the OS on every start."""
    global _cached_reduced, _cached_at
    override = os.environ.get("MD_REDUCED_MOTION")
    if override == "1":
        return True
    if override == "0":
        return False
    now = time.monotonic()
    if now - _cached_at > _CACHE_SECONDS:
        try:
            from ui.toolkit import kit as accessibility

            _cached_reduced = bool(accessibility.reduced_motion_enabled())
        except Exception:  # noqa: BLE001 - motion is cosmetic
            _cached_reduced = False
        _cached_at = now
    return _cached_reduced


_lively = False


_lively_listeners: "list[weakref.WeakMethod]" = []


def on_lively_changed(callback) -> None:
    """Call `callback()` (a bound method; held weakly) whenever the Lively setting really changes."""
    _lively_listeners.append(weakref.WeakMethod(callback))


_bounce = 50


def set_bounce(percent: int) -> None:
    """The "Bounciness" setting, 0 to 100: low is a firm spring, high overshoots and wobbles."""
    global _bounce
    _bounce = max(0, min(100, int(percent)))


def bounce_damping() -> float:
    """Spring damping for the current bounciness (34 at 0, 22 at the default 50, 10 at 100)."""
    return 34.0 - 24.0 * _bounce / 100.0


def set_lively(on: bool) -> None:
    """The "Lively motion" setting (off by default); the window sets it whenever the appearance is applied."""
    global _lively
    changed = _lively != bool(on)
    _lively = bool(on)
    if changed:
        for ref in list(_lively_listeners):
            method = ref()
            if method is None:
                _lively_listeners.remove(ref)
                continue
            try:
                method()
            except RuntimeError:
                _lively_listeners.remove(ref)  # the widget behind it was deleted
            except Exception:  # noqa: BLE001 - one broken listener must not stop the setting from applying
                suppressed.note()


def lively() -> bool:
    """True when springy, shape-changing motion should play: the setting is on and motion is not reduced."""
    return _lively and not reduced()


def alive() -> bool:
    """True when buttons, chips, switches and check boxes should spring under the pointer. This does not depend on
    the "Lively motion" setting (which adds the decorative extras); only the system's reduced-motion request stops it."""
    return not reduced()


def spring_step(x: float, v: float, target: float, dt: float, stiffness: float = 380.0, damping: float = 22.0):
    """One step of a damped spring (mass 1) toward `target`; returns the new (position, velocity).

    Small fixed sub-steps keep it stable for any frame time."""
    steps = max(1, int(dt / 0.004))
    h = dt / steps
    for _ in range(steps):
        v += (stiffness * (target - x) - damping * v) * h
        x += v * h
    return x, v


def spring_settled(x: float, v: float, target: float, eps: float = 0.002) -> bool:
    return abs(target - x) < eps and abs(v) < eps


def duration(token: str) -> int:
    """Milliseconds for a motion token ('fast', 'standard', 'emphasized', 'spring'); 0 when reduced."""
    return core.base.motion_ms(token, reduced())


def easing(token: str) -> QEasingCurve:
    name = core.base.MOTION_EASING.get(token, "InOutCubic")
    return QEasingCurve(getattr(QEasingCurve.Type, name))


class _SpringClock(QObject):
    """One 16 ms timer for every moving spring. Each spring used to own a timer; with hundreds of buttons that
    exhausted Windows' supply of precise timers ("Failed to create a precise timer")."""

    _instance: "_SpringClock | None" = None

    @classmethod
    def get(cls) -> "_SpringClock":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        self._springs: list[weakref.ref] = []
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def add(self, spring: "Spring") -> None:
        if not any(ref() is spring for ref in self._springs):
            self._springs.append(weakref.ref(spring))
        if not self._timer.isActive():
            self._timer.start()

    def remove(self, spring: "Spring") -> None:
        self._springs = [ref for ref in self._springs if ref() not in (None, spring)]
        if not self._springs:
            self._timer.stop()

    def _tick(self) -> None:
        for ref in list(self._springs):
            spring = ref()
            if spring is None:
                self._springs.remove(ref)
                continue
            try:
                spring._advance()
            except RuntimeError:  # the widget it was redrawing has been deleted
                suppressed.note()
                spring._active = False
                self.remove(spring)
        if not self._springs:
            self._timer.stop()


class Spring(QObject):
    """Follows a target with a bouncy spring while "Lively motion" is on; otherwise it just jumps there.

    Retargeting mid-flight keeps the current speed, so quick clicks flow into each other. The 16 ms timer runs only
    while the value is moving."""

    def __init__(
        self,
        parent: QObject | None = None,
        value: float = 0.0,
        on_value: Callable[[], None] | None = None,
        stiffness: float = 380.0,
        always: bool = False,
    ):
        super().__init__(parent)
        self._always = always  # springs even with "Lively motion" off (unless the system asks for reduced motion)
        self._stiffness = float(stiffness)
        self._clock = QElapsedTimer()
        self._x = float(value)
        self._v = 0.0
        self._target = float(value)
        self._on_value = on_value
        self._active = False

    @property
    def value(self) -> float:
        return self._x

    @property
    def target(self) -> float:
        return self._target

    @property
    def running(self) -> bool:
        return self._active

    def to(self, target: float) -> None:
        self._target = float(target)
        if not (lively() or (self._always and alive())):
            self.jump(target)
            return
        if not self._active:
            self._active = True
            self._clock.start()
            _SpringClock.get().add(self)

    def _stop(self) -> None:
        if self._active:
            self._active = False
            _SpringClock.get().remove(self)

    def jump(self, value: float) -> None:
        self._stop()
        self._x = self._target = float(value)
        self._v = 0.0
        self._emit()

    def _advance(self) -> None:
        # Real elapsed time, so a late timer tick (Windows timers can be 15 to 30 ms apart, or the window is busy
        # painting) does not slow the motion down; capped so a long stall does not make a big jump.
        dt = min(0.05, max(0.004, self._clock.restart() / 1000.0))
        damping = bounce_damping() * (self._stiffness / 380.0) ** 0.5
        self._x, self._v = spring_step(self._x, self._v, self._target, dt, stiffness=self._stiffness, damping=damping)
        if spring_settled(self._x, self._v, self._target):
            self._x, self._v = self._target, 0.0
            self._stop()
        self._emit()

    def _emit(self) -> None:
        if self._on_value is not None:
            self._on_value()


class Tween(QObject):
    """Animates one float toward a target.

    Retargeting mid-flight starts from the current value, so hover in/out
    flicker never jumps. `on_value` is called after every change (usually the
    owning widget's update()).
    """

    def __init__(
        self,
        parent: QObject | None = None,
        value: float = 0.0,
        on_value: Callable[[], None] | None = None,
        token: str = "standard",  # noqa: S107 (an animation speed name)
    ):
        super().__init__(parent)
        self._value = float(value)
        self._target = float(value)
        self._token = token
        self._on_value = on_value
        self._anim = QVariantAnimation(self)
        # Connect through a closure holding a weak reference rather than the
        # bound method. PySide registers a bound QObject method as a named
        # slot on the receiver; if a tick arrives while the Tween is being
        # torn down (app closing, owner widget deleted) that lookup fails
        # with "Slot 'Tween::' not found".
        ref = weakref.ref(self)

        def _forward(value, _ref=ref):
            tween = _ref()
            if tween is not None:
                tween._tick(value)

        self._anim.valueChanged.connect(_forward)

    @property
    def value(self) -> float:
        return self._value

    @property
    def target(self) -> float:
        return self._target

    @property
    def running(self) -> bool:
        return self._anim.state() == QVariantAnimation.Running

    def _set(self, value: float) -> None:
        self._value = float(value)
        if self._on_value is not None:
            self._on_value()

    def _tick(self, value) -> None:
        self._set(value)

    def to(self, target: float, token: str | None = None) -> None:
        """Animate to `target` (instantly when motion is reduced)."""
        target = float(target)
        self._target = target
        use = token or self._token
        ms = duration(use)
        self._anim.stop()
        if ms <= 0 or abs(target - self._value) < 1e-6:
            self._set(target)
            return
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(easing(use))
        self._anim.start()

    def jump(self, value: float) -> None:
        """Set the value with no animation."""
        self._anim.stop()
        self._target = float(value)
        self._set(value)
