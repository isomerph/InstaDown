import time
import unittest
from types import SimpleNamespace

import _testkit  # noqa: F401


class DhtNoteTests(unittest.TestCase):
    def _engine(self, nodes, dht=True):
        from core.downloads.torrent import TorrentEngine

        engine = TorrentEngine.__new__(TorrentEngine)
        engine.settings = {"dht": dht, "listen_port": 6881}
        engine._events = []
        engine.session = SimpleNamespace(status=lambda: SimpleNamespace(dht_nodes=nodes))
        engine.__dict__["_dht_since"] = time.monotonic() - 100
        return engine

    def test_no_nodes_after_a_while_is_explained_once(self):
        engine = self._engine(0)
        engine._watch_dht()
        engine._watch_dht()
        messages = [e["message"] for e in engine._events]
        self.assertEqual(len(messages), 1)
        self.assertIn("UDP on port 6881", messages[0])

    def test_nodes_found_or_dht_off_or_too_early_stay_quiet(self):
        for engine in (self._engine(5), self._engine(0, dht=False)):
            engine._watch_dht()
            self.assertEqual(engine._events, [])
        early = self._engine(0)
        early.__dict__["_dht_since"] = time.monotonic()
        early._watch_dht()
        self.assertEqual(early._events, [])


if __name__ == "__main__":
    unittest.main()
