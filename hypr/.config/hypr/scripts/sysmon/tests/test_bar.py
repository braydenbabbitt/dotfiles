import json
import os
import tempfile
import time
import unittest

import bar

ICON = "\U000F0A07"


def gpu(reserved=False, leases=()):
    return {"reserved": reserved, "locks": [], "leases": [{"holder": f"x/{t}", "tier": t} for t in leases]}


def hermes(attention=(), jobs=()):
    return {
        "services": [{"name": "router", "active": True}],
        "attention": [{"level": level, "text": "t"} for level in attention],
        "jobs": [{"id": n, "key": f"k{n}", "title": "j", "state": s} for n, s in enumerate(jobs)],
    }


def icon_color(text):
    return text.split("color='", 1)[1].split("'", 1)[0]


class BarJsonTest(unittest.TestCase):
    def test_all_clear(self):
        out = bar.bar_json(gpu(), hermes())
        self.assertIn(ICON, out["text"])
        self.assertEqual(icon_color(out["text"]), bar.GREY)
        self.assertNotIn("⚠", out["text"])
        self.assertNotIn("⠋", out["text"])
        self.assertEqual(out["class"], "ok")

    def test_icon_colour_follows_gpu(self):
        cases = [
            (gpu(leases=["chat", "background"]), bar.GREEN),
            (gpu(leases=["background"]), bar.BLUE),
            (gpu(reserved=True, leases=["chat"]), bar.RED),
            (None, bar.DIM),
        ]
        for status, colour in cases:
            with self.subTest(colour=colour):
                self.assertEqual(icon_color(bar.bar_json(status, hermes())["text"]), colour)

    def test_problems_and_running_job(self):
        out = bar.bar_json(gpu(), hermes(attention=["bad", "bad", "warn"], jobs=["running", "done"]))
        self.assertIn(f"<span color='{bar.RED}'>⚠2</span>", out["text"])
        self.assertNotIn("⚠3", out["text"])
        self.assertIn("⠋", out["text"])
        self.assertEqual(out["class"], "problem")

class StateFileTest(unittest.TestCase):
    def assert_down(self, out):
        self.assertEqual(icon_color(out["text"]), bar.DIM)
        self.assertNotIn("⚠", out["text"])
        self.assertEqual(out["class"], "down")

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assert_down(bar.bar_from_state_file(os.path.join(d, "bar.json")))

    def test_stale_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bar.json")
            with open(path, "w") as f:
                json.dump(bar.bar_json(gpu(), hermes(attention=["bad"])), f)
            old = time.time() - 6
            os.utime(path, (old, old))
            self.assert_down(bar.bar_from_state_file(path))

    def test_fresh_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bar.json")
            expected = bar.bar_json(gpu(leases=["chat"]), hermes())
            with open(path, "w") as f:
                json.dump(expected, f)
            self.assertEqual(bar.bar_from_state_file(path), expected)


if __name__ == "__main__":
    unittest.main()
