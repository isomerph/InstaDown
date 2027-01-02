"""A list of proxies used in turn, with failed ones set aside for a while (no Qt)."""

import os
import re
import socket
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ("http", "https", "socks4", "socks4a", "socks5", "socks5h")
MAX_PROXIES = 50
COOLDOWN_SECONDS = 300.0
PROBE_EVERY = 600.0  # seconds before a proxy's connect time is measured again
PROBE_TIMEOUT = 3.0
SLOW_CONNECT_FLOOR = 0.5  # a connect time under this (seconds) is never held against a proxy


def _valid_proxy(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme.lower() in ALLOWED_SCHEMES
            and bool(parts.hostname)
            and parts.port is not None
            and not parts.path.strip("/")
            and not parts.query
        )
    except ValueError:
        return False


def parse_proxy_list(text) -> tuple[list[str], list[str]]:
    """Split ``text`` (commas, semicolons, spaces or new lines between entries) into (usable, rejected) proxies.

    A usable proxy is ``scheme://[user:password@]host:port`` with a proxy scheme (http, https, socks4, socks5, ...).
    Duplicates are dropped, order is kept, and at most MAX_PROXIES are used. Anything else (a ``file://`` URL, a bare
    host, a port out of range) is returned as rejected so the caller can say so."""
    if not isinstance(text, str):
        return [], []
    good: list[str] = []
    bad: list[str] = []
    for token in re.split(r"[,;\s]+", text.strip()):
        if not token:
            continue
        if _valid_proxy(token):
            if token not in good:
                good.append(token)
        else:
            bad.append(token)
    return good[:MAX_PROXIES], bad


def mask_proxy(url: str) -> str:
    """The proxy without its credentials, for logs and the interface."""
    try:
        parts = urlsplit(url)
        if parts.username is None and parts.password is None:
            return url
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://***@{host}{port}"
    except ValueError:
        return "(proxy)"


class ProxyPool:
    """Hands out proxies round-robin and skips ones that recently failed.

    When every proxy is cooling down the one that failed longest ago is used: a download never silently goes out
    without a proxy, because that would reveal the real address the proxy was meant to hide."""

    def __init__(
        self, proxies: list[str], cooldown: float = COOLDOWN_SECONDS, clock: Callable[[], float] = time.monotonic
    ):
        self.proxies: list[str] = list(dict.fromkeys(proxies))[:MAX_PROXIES]
        self.cooldown = cooldown
        self._clock = clock
        self._next = 0
        self._failed_at: dict[str, float] = {}  # proxy -> time of its last failure
        self._speed: dict[str, float] = {}  # proxy -> smoothed bytes per second of finished downloads
        self._latency: dict[str, float] = {}  # proxy -> smoothed seconds to open a connection to it
        self._probed_at: dict[str, float] = {}
        self._probing = False
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        return bool(self.proxies)

    def pick(self) -> str | None:
        with self._lock:
            if not self.proxies:
                return None
            now = self._clock()
            count = len(self.proxies)
            usable = []
            for step in range(count):
                index = (self._next + step) % count
                proxy = self.proxies[index]
                failed = self._failed_at.get(proxy)
                if failed is None or now - failed >= self.cooldown:
                    usable.append((index, proxy))
            if usable:
                # A proxy that measured less than half as fast as the best one waits behind the others; one that
                # was never measured is tried (so it gets measured).
                best = max((self._speed.get(p, 0.0) for _i, p in usable), default=0.0)
                # Likewise one whose connection takes more than three times as long to open as the quickest one's
                # (and over half a second) waits behind it.
                quickest = min((self._latency[p] for _i, p in usable if p in self._latency), default=0.0)
                for index, proxy in usable:
                    speed = self._speed.get(proxy)
                    latency = self._latency.get(proxy)
                    slow = latency is not None and latency > max(SLOW_CONNECT_FLOOR, 3 * quickest)
                    if (speed is None or speed >= best / 2) and not slow:
                        self._next = (index + 1) % count
                        return proxy
            oldest = min(self.proxies, key=lambda p: self._failed_at.get(p, 0.0))
            self._next = (self.proxies.index(oldest) + 1) % count
            return oldest

    def report_failure(self, proxy: str | None) -> None:
        if proxy in self.proxies:
            with self._lock:
                self._failed_at[proxy] = self._clock()

    def report_success(self, proxy: str | None, speed: float | None = None) -> None:
        """A download finished through ``proxy``; ``speed`` (bytes per second) feeds the throughput score."""
        if proxy is None:
            return
        with self._lock:
            self._failed_at.pop(proxy, None)
            if proxy in self.proxies and isinstance(speed, int | float) and speed > 0:
                old = self._speed.get(proxy)
                self._speed[proxy] = float(speed) if old is None else 0.7 * old + 0.3 * float(speed)

    def report_latency(self, proxy: str, seconds: float) -> None:
        """How long opening a connection to ``proxy`` took (smoothed, so one odd measurement does not decide)."""
        if proxy in self.proxies and isinstance(seconds, int | float) and seconds >= 0:
            with self._lock:
                old = self._latency.get(proxy)
                self._latency[proxy] = float(seconds) if old is None else 0.5 * old + 0.5 * float(seconds)

    def latency_of(self, proxy: str) -> float | None:
        with self._lock:
            return self._latency.get(proxy)

    def probe(self, timeout: float = PROBE_TIMEOUT, connect: Callable = socket.create_connection) -> None:
        """Measure how fast each proxy accepts a connection (not done again within PROBE_EVERY seconds). A proxy that
        does not answer at all counts as a failure, like any other. Blocks: run it on a worker thread."""
        for proxy in list(self.proxies):
            with self._lock:
                last = self._probed_at.get(proxy)
                if last is not None and self._clock() - last < PROBE_EVERY:
                    continue
                self._probed_at[proxy] = self._clock()
            try:
                parts = urlsplit(proxy)
                started = time.monotonic()
                connection = connect((parts.hostname, parts.port), timeout)
            except (OSError, ValueError):
                self.report_failure(proxy)
                continue
            self.report_latency(proxy, time.monotonic() - started)
            try:
                connection.close()
            except OSError:
                pass  # closing a probe socket that is already gone changes nothing

    def probe_in_background(self) -> None:
        """Start ``probe`` on a daemon thread unless one is running; returns at once."""
        if os.environ.get("MD_NO_PROXY_PROBE"):
            return
        with self._lock:
            if self._probing:
                return
            self._probing = True

        def work() -> None:
            try:
                self.probe()
            finally:
                self._probing = False

        threading.Thread(target=work, name="proxy-probe", daemon=True).start()

    def speed_of(self, proxy: str) -> float | None:
        with self._lock:
            return self._speed.get(proxy)

    def healthy(self) -> list[str]:
        with self._lock:
            now = self._clock()
            return [p for p in self.proxies if p not in self._failed_at or now - self._failed_at[p] >= self.cooldown]
