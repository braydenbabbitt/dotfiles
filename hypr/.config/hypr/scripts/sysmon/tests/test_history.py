import unittest

from history import History


class HistoryTest(unittest.TestCase):
    def test_keeps_newest_in_order(self):
        h = History(120)
        for v in range(130):
            h.append(float(v))
        self.assertEqual(h.values(), [float(v) for v in range(10, 130)])
        self.assertEqual(h.max(), 129.0)

    def test_empty_max(self):
        self.assertEqual(History(120).max(), 0.0)


if __name__ == "__main__":
    unittest.main()
