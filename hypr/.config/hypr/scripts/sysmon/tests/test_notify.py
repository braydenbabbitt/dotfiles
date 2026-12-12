import os
import tempfile
import unittest

import notify


def hermes(down=(), failed=(), titles=None):
    titles = titles or {}
    return {
        "services": [{"name": n, "active": n not in down} for n in ("router", "tts")],
        "attention": [],
        "jobs": [{"id": i, "key": k, "title": titles.get(k, k), "state": "failed"} for i, k in enumerate(failed)],
    }


class HermesWatcherTest(unittest.TestCase):
    def test_first_observation_is_silent(self):
        w = notify.HermesWatcher()
        self.assertEqual(w.observe(hermes(down=["tts"], failed=["a"])), [])

    def test_service_going_down(self):
        w = notify.HermesWatcher()
        w.observe(hermes())
        notes = w.observe(hermes(down=["tts"]))
        self.assertEqual(len(notes), 1)
        app, urgency, summary, _ = notes[0]
        self.assertEqual((app, urgency), ("hermes-panel", "critical"))
        self.assertIn("tts", summary)
        self.assertEqual(w.observe(hermes(down=["tts"])), [])

    def test_job_turning_failed(self):
        w = notify.HermesWatcher()
        w.observe(hermes(failed=["old"]))
        notes = w.observe(hermes(failed=["old", "new"], titles={"new": "bench coder"}))
        self.assertEqual(len(notes), 1)
        app, urgency, _, body = notes[0]
        self.assertEqual((app, urgency), ("hermes-panel", "normal"))
        self.assertEqual(body, "bench coder")

    def test_unreachable_transitions(self):
        w = notify.HermesWatcher()
        self.assertEqual(w.observe(None), [])
        self.assertEqual(w.observe(hermes(down=["tts"])), [])
        notes = w.observe(None)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][1], "critical")
        self.assertIn("isn't answering", notes[0][2])
        self.assertEqual(w.observe(None), [])
        self.assertEqual(w.observe(hermes(down=["router"], failed=["x"])), [])

class GpuEventTest(unittest.TestCase):
    def test_reserved(self):
        app, urgency, summary, body = notify.gpu_event_notification(
            '{"kind":"reserved-changed","reserved":true,"owners":["game"]}')
        self.assertEqual((app, urgency, summary), ("gpu-arbiter", "normal", "GPU reserved"))
        self.assertIn("game", body)

    def test_released(self):
        n = notify.gpu_event_notification('{"kind":"reserved-changed","reserved":false,"owners":[]}')
        self.assertEqual(n[1:3], ("low", "GPU released"))

    def test_chat_lease_revoked(self):
        _, urgency, summary, body = notify.gpu_event_notification(
            '{"kind":"lease-revoked","holder":"llama-swap/coder","tier":"chat","reason":"reserved"}')
        self.assertEqual(urgency, "normal")
        self.assertIn("llama-swap/coder", summary)
        self.assertIn("reserved", body)

    def test_ignored(self):
        for line in [
            '{"kind":"lease-revoked","holder":"ollama/q","tier":"background","reason":"busy"}',
            '{"kind":"lock-taken","owner":"game"}',
            'not json',
            '',
        ]:
            with self.subTest(line=line):
                self.assertIsNone(notify.gpu_event_notification(line))

class EventFollowerTest(unittest.TestCase):
    def test_follows_appends_partials_and_rotation(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "events.jsonl")
            with open(path, "w") as f:
                f.write("old1\nold2\n")
            follower = notify.EventFollower(path)
            self.assertEqual(follower.read_new(), [])

            with open(path, "a") as f:
                f.write("new1\nhalf")
            self.assertEqual(follower.read_new(), ["new1"])
            with open(path, "a") as f:
                f.write("-done\n")
            self.assertEqual(follower.read_new(), ["half-done"])

            os.rename(path, path + ".1")
            with open(path, "w") as f:
                f.write("rotated\n")
            self.assertEqual(follower.read_new(), ["rotated"])

            with open(path, "w") as f:
                f.write("x\n")
            self.assertEqual(follower.read_new(), ["x"])

    def test_missing_file_then_created(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "events.jsonl")
            follower = notify.EventFollower(path)
            self.assertEqual(follower.read_new(), [])
            with open(path, "w") as f:
                f.write("first\n")
            self.assertEqual(follower.read_new(), ["first"])


if __name__ == "__main__":
    unittest.main()
