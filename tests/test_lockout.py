import os
import sys
import tempfile
import unittest

root = os.path.join(os.path.dirname(__file__), "..")
sys.path[:0] = [os.path.join(root, "node"), os.path.join(root, "pistar")]

import lockout_listener as node  # noqa: E402
import lockout_watcher as pi  # noqa: E402


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class LockoutTest(unittest.TestCase):
    def make(self, **over):
        self.clock, self.sent, self.marker = Clock(), [], False
        cfg = dict(node.DEFAULTS, NODE="1", **over)
        return node.Lockout(cfg, lambda n: self.sent.append(n) or True,
                            lambda: self.marker, self.clock)

    def later(self, lock, seconds):
        self.clock.now += seconds
        lock.tick()

    def test_block_release_and_telemetry(self):
        lock = self.make()
        lock.active()
        lock.active()
        self.assertEqual(self.sent, [3, 34])
        lock.idle()
        self.assertEqual(self.sent, [3, 34, 34, 2])
        self.later(lock, 299)
        self.assertNotIn(35, self.sent)
        self.later(lock, 1)
        self.assertEqual(self.sent[-1], 35)

    def test_new_digital_restarts_telemetry_timer(self):
        lock = self.make()
        lock.active()
        lock.idle()
        self.later(lock, 200)
        lock.active()
        self.later(lock, 150)
        self.assertNotIn(35, self.sent)

    def test_telemetry_off_site_never_restores(self):
        lock = self.make(MANAGE_TELEMETRY="no")
        lock.active()
        lock.idle()
        self.later(lock, 9999)
        self.assertNotIn(35, self.sent)

    def test_hold(self):
        lock = self.make(HOLD_SECONDS="10")
        lock.active()
        lock.idle()
        self.later(lock, 9)
        self.assertTrue(lock.blocked)
        self.later(lock, 1)
        self.assertFalse(lock.blocked)

    def test_failsafe(self):
        lock = self.make()
        lock.active()
        self.later(lock, 179)
        self.assertTrue(lock.blocked)
        self.later(lock, 1)
        self.assertEqual(self.sent[-1], 2)

    def test_manual_disable_is_respected(self):
        lock = self.make()
        lock.active()
        self.marker = True
        lock.idle()
        self.later(lock, 999)
        self.assertNotIn(2, self.sent)
        self.assertNotIn(35, self.sent)

    def test_manual_enable_during_digital_blocks_again(self):
        lock = self.make()
        self.marker = True
        lock.active()
        lock.tick()
        del self.sent[:]
        self.marker = False
        lock.tick()
        self.assertEqual(self.sent, [3, 34])

    def test_failed_release_retries(self):
        lock = self.make()
        lock.active()
        lock.run_cop = lambda n: False
        lock.idle()
        self.assertTrue(lock.blocked)
        lock.run_cop = lambda n: True
        lock.tick()
        self.assertFalse(lock.blocked)

    def checked(self, states):
        lock = self.make(VERIFY_SECONDS="30")
        lock.tx_enabled = lambda: states.pop(0)
        lock.active()
        lock.idle()
        del self.sent[:]
        return lock

    def test_check_leaves_enabled_tx_alone(self):
        lock = self.checked([True])
        self.later(lock, 30)
        self.later(lock, 30)
        self.assertEqual(self.sent, [])

    def test_check_resends_until_enabled(self):
        lock = self.checked([False, None, True])
        self.later(lock, 29)
        self.assertEqual(self.sent, [])
        for seconds in (1, 30, 30, 30):
            self.later(lock, seconds)
        self.assertEqual(self.sent, [34, 2, 34, 2])

    def test_check_gives_up(self):
        lock = self.checked([False] * 4)
        for _ in range(6):
            self.later(lock, 30)
        self.assertEqual(self.sent.count(2), 3)

    def test_check_skipped_for_new_digital_or_manual_disable(self):
        lock = self.checked([])
        lock.active()
        self.later(lock, 60)
        lock.idle()
        self.marker = True
        del self.sent[:]
        self.later(lock, 30)
        self.assertEqual(self.sent, [])

    def test_restart_while_blocked(self):
        lock = self.make()
        lock.restore({"blocked": True})
        lock.idle()
        self.assertEqual(self.sent, [34, 2])


class StatusTest(unittest.TestCase):
    def test_reads_system_line(self):
        for text, want in (("System....................: ENABLED", True),
                           ("System....................: DISABLED", False),
                           ("Selected system state.....: 0", None)):
            with tempfile.NamedTemporaryFile("w", delete=False) as fake:
                fake.write("#!/bin/sh\necho '%s'\n" % text)
            os.chmod(fake.name, 0o755)
            cfg = dict(node.DEFAULTS, NODE="1", DRY_RUN="no", ASTERISK=fake.name)
            self.assertEqual(node.make_status(cfg)(), want, text)
            os.unlink(fake.name)


class WatchTest(unittest.TestCase):
    def test_logs_changes_only_and_names_the_cause(self):
        clock = Clock()
        lock = node.Lockout(dict(node.DEFAULTS, NODE="1"), lambda n: True,
                            lambda: False, clock)
        states = [True, True, False, False]
        watch = node.StateWatch(node.DEFAULTS, lambda: states.pop(0), lock, clock)
        with self.assertLogs("lockout") as logs:
            for _ in range(3):
                watch.tick()
                watch.tick()
                clock.now += 10
            lock.blocked, watch.last = True, ()
            watch.tick()
        self.assertEqual([r.getMessage() for r in logs.records], [
            "AllStar system is ENABLED",
            "AllStar system is DISABLED, and not by the lockout",
            "AllStar system is DISABLED (lockout, digital in use)"])

    def test_log_file_is_capped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "lockout.log")
            node.add_log_file(dict(node.DEFAULTS, LOG_FILE=path, LOG_MAX_KB="1"))
            handler = node.log.handlers[-1]
            try:
                for number in range(200):
                    node.log.warning("line %d", number)
                self.assertEqual(sorted(os.listdir(folder)),
                                 ["lockout.log", "lockout.log.1"])
                self.assertLessEqual(os.path.getsize(path), 1024)
            finally:
                node.log.removeHandler(handler)
                handler.close()


class RunnerTest(unittest.TestCase):
    def run_fake(self, script):
        with tempfile.TemporaryDirectory() as folder:
            fake = os.path.join(folder, "asterisk")
            with open(fake, "w") as handle:
                handle.write("#!/bin/sh\ncd %s\n%s\n" % (folder, script))
            os.chmod(fake, 0o755)
            cfg = dict(node.DEFAULTS, NODE="1", DRY_RUN="no", ASTERISK=fake)
            return node.make_runner(cfg)(2)

    def test_busy_command_is_sent_again(self):
        self.assertTrue(self.run_fake(
            "[ -f seen ] && exit 0; touch seen; echo 'Node 1 is busy.'"))

    def test_back_to_back_commands_are_spaced(self):
        cfg = dict(node.DEFAULTS, NODE="1", DRY_RUN="no", ASTERISK="/bin/true")
        run = node.make_runner(cfg)
        start = node.time.monotonic()
        self.assertTrue(run(34) and run(2))
        self.assertGreaterEqual(node.time.monotonic() - start, node.COMMAND_GAP)

    def test_rejected_command_is_a_failure(self):
        self.assertFalse(self.run_fake("echo 'Node 1 is busy.'"))
        self.assertFalse(self.run_fake("echo 'Unknown node number 1.'"))


class MessageTest(unittest.TestCase):
    def test_signature_age_and_replay(self):
        check = node.Verifier("k", 120)
        packet = pi.build_packet("k", "active", 5000.0)
        self.assertEqual(check.parse(packet, 5000.0), "active")
        self.assertIsNone(check.parse(packet, 5001.0))
        self.assertIsNone(check.parse(pi.build_packet("x", "idle", 5002.0), 5002.0))
        self.assertIsNone(check.parse(pi.build_packet("k", "idle", 5003.0), 9999.0))
        self.assertIsNone(check.parse(b"junk", 5003.0))


class WatcherTest(unittest.TestCase):
    def test_all_modes_and_ignored(self):
        clock = Clock()
        track = pi.ModeTracker("Idle,Lockout", 240, clock)
        for mode in ("P25", "DMR", "System Fusion", "NXDN", "D-Star", "M17"):
            track.feed(["M: 2026-01-01 00:00:00.000 Mode set to " + mode])
            self.assertEqual(track.state(), "active", mode)
        for mode in ("Idle", "Lockout"):
            track.feed(["M: 2026-01-01 00:00:00.000 Mode set to " + mode])
            self.assertEqual(track.state(), "idle", mode)
        track.feed(["M: 2026-01-01 00:00:00.000 Mode set to P25"])
        clock.now += 240
        self.assertEqual(track.state(), "idle")

    def test_follow_partial_lines_and_new_day(self):
        with tempfile.TemporaryDirectory() as folder:
            first = os.path.join(folder, "MMDVM-2026-01-01.log")
            with open(first, "w") as handle:
                handle.write("one\ntw")
            follow = pi.LogFollower(folder, "MMDVM")
            self.assertEqual(follow.lines(), ["one"])
            with open(first, "a") as handle:
                handle.write("o\n")
            with open(os.path.join(folder, "MMDVM-2026-01-02.log"), "w") as handle:
                handle.write("three\n")
            self.assertEqual(follow.lines(), ["two", "three"])


if __name__ == "__main__":
    unittest.main()
