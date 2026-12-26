"""A small thread-safe cache. Entries expire, so changed data is seen without a restart."""
import threading
import time
from collections import OrderedDict


class TTLCache:
    def __init__(self, seconds, size):
        self._seconds, self._size = seconds, size
        self._items, self._lock = OrderedDict(), threading.Lock()

    def get(self, key, load):
        """Returns the saved value, or calls load() and saves its result. Errors are not saved."""
        now = time.monotonic()
        with self._lock:
            value, until = self._items.get(key, (None, 0))
            if until > now:
                self._items.move_to_end(key)
                return value
        value = load()
        with self._lock:
            self._items[key] = (value, now + self._seconds)
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)
        return value
