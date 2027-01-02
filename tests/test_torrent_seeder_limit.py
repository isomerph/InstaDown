"""F36: stop seeding when enough other people already seed the torrent."""

import unittest
from types import SimpleNamespace as N

import _testkit  # noqa: F401
from core.downloads import torrent as T


class OtherSeedersTests(unittest.TestCase):
    def test_the_count_is_the_larger_of_the_peer_list_and_the_trackers_count_without_us(self):
        self.assertEqual(T.other_seeders(N(list_seeds=3, num_seeds=1, num_complete=-1)), 3)
        self.assertEqual(T.other_seeders(N(list_seeds=0, num_seeds=2, num_complete=-1)), 2)
        self.assertEqual(T.other_seeders(N(list_seeds=1, num_seeds=0, num_complete=8)), 7)  # 8 complete includes us
        self.assertEqual(T.other_seeders(N(list_seeds=0, num_seeds=0, num_complete=0)), 0)

    def test_missing_or_odd_values_count_as_none(self):
        self.assertEqual(T.other_seeders(N()), 0)
        self.assertEqual(T.other_seeders(N(list_seeds=None, num_seeds=None, num_complete=None)), 0)


class FakeHandle:
    def __init__(self, status):
        self._status = status
        self.paused = False

    def is_valid(self):
        return True

    def status(self, *_a):
        return self._status

    def unset_flags(self, *_a):
        pass

    def pause(self):
        self.paused = True


class RuleTests(unittest.TestCase):
    def engine(self, **settings):
        engine = object.__new__(T.TorrentEngine)
        engine.settings = {name: default for name, default, *_rest in T.SETTINGS_TABLE}
        engine.settings.update(settings)
        engine._meta = {"t": {}}
        engine.events_seen = []
        engine._event = lambda kind, ident, text="": engine.events_seen.append((kind, text))
        return engine

    def seeding_status(self, **extra):
        base = dict(
            is_finished=True,
            total_wanted=10,
            total_wanted_done=10,
            flags=0,
            all_time_download=10,
            all_time_upload=1,
            seeding_duration=5,
            list_seeds=0,
            num_seeds=0,
            num_complete=-1,
        )
        base.update(extra)
        return N(**base)

    def run_rule(self, status, **settings):
        engine = self.engine(**settings)
        handle = FakeHandle(status)
        engine._handles = {"t": handle}
        engine._enforce_seeding_limits()
        return engine, handle

    def test_the_rule_is_off_by_default_and_has_a_sane_default_count(self):
        self.assertFalse(self.engine().settings["seeder_limit_enabled"])
        self.assertEqual(self.engine().settings["seeder_limit"], 5)
        _engine, handle = self.run_rule(self.seeding_status(list_seeds=50))
        self.assertFalse(handle.paused)

    def test_enough_other_seeders_stop_a_finished_torrent_with_a_reason(self):
        engine, handle = self.run_rule(self.seeding_status(list_seeds=6), seeder_limit_enabled=True, seeder_limit=5)
        self.assertTrue(handle.paused)
        kind, text = engine.events_seen[0]
        self.assertEqual(kind, "limit_pause")
        self.assertIn("5 other people", text)

    def test_too_few_seeders_keep_it_seeding(self):
        _engine, handle = self.run_rule(self.seeding_status(list_seeds=4), seeder_limit_enabled=True, seeder_limit=5)
        self.assertFalse(handle.paused)

    def test_a_download_in_progress_is_never_stopped_by_it(self):
        status = self.seeding_status(is_finished=False, total_wanted_done=3, list_seeds=99)
        _engine, handle = self.run_rule(status, seeder_limit_enabled=True, seeder_limit=1)
        self.assertFalse(handle.paused)


if __name__ == "__main__":
    unittest.main()
