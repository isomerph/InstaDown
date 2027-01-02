"""Shared pieces of the torrent test files: a loopback-only engine setup, waiting helpers and sample feeds."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

LOCAL = dict(
    dht=False,
    lsd=False,
    upnp=False,
    natpmp=False,
    use_ipv6=False,
    network_interface="127.0.0.1",
    listen_port=0,
    resume_save_seconds=10,
)


LOCAL_torrent_api = dict(
    dht=False, lsd=False, upnp=False, natpmp=False, use_ipv6=False, network_interface="127.0.0.1", listen_port=0
)


def read_when_flushed(path, expected, timeout=10.0):
    """Read a downloaded file, waiting for the disk cache to catch up (Windows maps files into memory)."""
    deadline = time.time() + timeout
    data = b""
    while time.time() < deadline:
        try:
            data = Path(path).read_bytes()
        except OSError:
            data = b""
        if data == expected:
            break
        time.sleep(0.2)
    return data


def seed_port(engine, timeout=15.0):
    """The port an engine listens on. A session started on port 0 learns its port a moment after it starts (slow
    Windows runners reported 0 here once), so wait for a real one."""
    deadline = time.time() + timeout
    port = 0
    while time.time() < deadline:
        port = engine.global_status()["listen_port"]
        if port:
            return port
        time.sleep(0.1)
    return port


def wait_for(engine_list, ident, states, timeout=30.0, engine=None):
    deadline = time.time() + timeout
    row = {}
    while time.time() < deadline:
        for e in engine_list:
            e.tick()
        row = next((t for t in (engine or engine_list[0]).torrents() if t["id"] == ident), {})
        if row.get("state") in states:
            for _ in range(5):  # let the disk writes and the file table settle on a slow machine
                time.sleep(0.1)
                for e in engine_list:
                    e.tick()
            return next((t for t in (engine or engine_list[0]).torrents() if t["id"] == ident), row)
        time.sleep(0.1)
    raise AssertionError(f"timed out; last row: {row}")


RSS_SAMPLE = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Show S01E01 1080p</title><guid>g1</guid><enclosure url="https://x.example/a.torrent" type="application/x-bittorrent"/></item>
<item><title>Show S01E02 720p</title><guid>g2</guid><link>magnet:?xt=urn:btih:%s&amp;dn=e2</link></item>
<item><title>No torrent here</title><guid>g3</guid><link>https://x.example/page.html</link></item>
</channel></rss>""" % (b"ab" * 20)
ATOM_SAMPLE = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom one</title><id>a1</id>
<link href="https://y.example/one.torrent"/></entry></feed>"""
