import unittest

import app

MONITORS = [
    {"name": "HDMI-A-1", "x": 0, "y": 0, "width": 2560, "height": 1440, "scale": 1.0},
    {"name": "DP-2", "x": 2560, "y": 0, "width": 2560, "height": 1440, "scale": 1.0},
    {"name": "DP-3", "x": 5120, "y": 0, "width": 3840, "height": 2160, "scale": 1.5},
]


class MonitorAtTest(unittest.TestCase):
    def test_finds_monitor(self):
        self.assertEqual(app.monitor_at(10, 5, MONITORS), "HDMI-A-1")
        self.assertEqual(app.monitor_at(2560, 0, MONITORS), "DP-2")
        self.assertEqual(app.monitor_at(7600, 1400, MONITORS), "DP-3")

    def test_scaled_size_honoured(self):
        self.assertIsNone(app.monitor_at(5120 + 2600, 10, MONITORS))
        self.assertIsNone(app.monitor_at(6000, 1500, MONITORS))

    def test_off_every_monitor(self):
        self.assertIsNone(app.monitor_at(-5, 10, MONITORS))


if __name__ == "__main__":
    unittest.main()
