from collections import deque


class History:
    def __init__(self, capacity):
        self._values = deque(maxlen=capacity)

    def append(self, value):
        self._values.append(value)

    def values(self):
        return list(self._values)

    def max(self):
        return max(self._values, default=0.0)
