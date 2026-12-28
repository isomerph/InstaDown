"""Shared by the integration test files: a fake download manager and API backend standing in for the app."""

import os
import sys

import _testkit  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.system.integration import ApiBackend  # noqa: E402


class FakeManager:
    def __init__(self):
        self.queue_items = {
            "item1": {"status": "Queued", "title": "A", "url": "https://x.test/a", "secret": object()},
            "item2": {"status": "Failed", "title": "B", "url": "https://x.test/b", "error": "boom"},
        }
        self.queue_paused = False
        self.calls = []

    def summary_counts(self):
        return {"active": 0, "queued": 1, "paused": 0, "done": 0, "failed": 1}

    def get_item(self, i):
        return self.queue_items.get(i)

    def pause_item(self, i):
        self.calls.append(("pause", i))
        self.queue_items[i]["status"] = "Paused"

    def resume_item(self, i):
        self.calls.append(("resume", i))

    def cancel_item(self, i):
        self.calls.append(("cancel", i))

    def retry_item(self, i):
        self.calls.append(("retry", i))

    def remove_item(self, i):
        self.calls.append(("remove", i))
        return self.queue_items.pop(i)

    def pause_all(self):
        self.calls.append("pause_all")
        return 1

    def resume_all(self):
        return 2

    def cancel_all(self):
        return (3, 0)

    def retry_all_failed(self):
        return 1


class FakeBackend(ApiBackend):
    version = "9.9"

    def __init__(self):
        self.mgr = FakeManager()
        self.added = []

    def manager(self):
        return self.mgr

    def add_urls(self, urls, folder, sha256="", mirrors=None, allow_duplicates=False, headers=None):
        self.allow_duplicates = allow_duplicates
        self.headers = headers
        self.added.append((urls, folder, sha256) if sha256 else (urls, folder))
        self.mirrors = mirrors
        ids = []
        for u in urls:
            iid = f"item{len(self.mgr.queue_items) + 1}"
            self.mgr.queue_items[iid] = {"status": "Queued", "title": u, "url": u}
            ids.append(iid)
        return ids

    def history(self, query, limit):
        return [{"title": f"hit {query}", "limit": limit}]

    dups = []

    def last_duplicates(self):
        return list(self.dups)


TOKEN = "t" * 32


GOOD = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}
