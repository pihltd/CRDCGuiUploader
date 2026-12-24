"""Measures how long a file has taken, and estimates how much longer it will take."""
import threading
import time
from collections import deque


class TransferTimer:
    WINDOW = 30  # the estimate uses the speed of the last 30 seconds
    WARM_UP = 3  # seconds to wait before the first estimate
    INTERVAL = 0.5  # seconds between measurements

    def __init__(self, size, clock=time.monotonic):
        self.size = size
        self.clock = clock
        self.started = clock()
        self.done = 0  # position in the file
        self.sent = 0  # bytes that were really transferred, which decide the speed
        self.samples = deque([(self.started, 0)])  # (time, bytes sent until then)
        self.lock = threading.Lock()  # bytes are added in other threads than the window's

    def add(self, count, jump=False):
        """jump is for a change of position without a transfer, when an upload is resumed."""
        with self.lock:
            self.done += count
            if jump:
                return
            self.sent += count
            now = self.clock()
            if now - self.samples[-1][0] >= self.INTERVAL:
                self.samples.append((now, self.sent))
                self._forget_old_samples(now)

    def _forget_old_samples(self, now):
        # Keep one sample from before the window, as the starting point
        while len(self.samples) > 1 and self.samples[1][0] <= now - self.WINDOW:
            self.samples.popleft()

    def elapsed(self):
        return self.clock() - self.started

    def remaining(self):
        """Seconds until the file is done, or None if that can't be estimated."""
        with self.lock:
            now = self.clock()
            if self.done >= self.size:
                return 0
            if now - self.started < self.WARM_UP:
                return None
            self._forget_old_samples(now)
            since, sent_before = self.samples[0]
            sent = self.sent - sent_before
            if sent <= 0 or now <= since:
                return None  # nothing was sent lately
            return (self.size - self.done) * (now - since) / sent

    def text(self):
        parts = [f'Elapsed: {readable_time(self.elapsed())}']
        remaining = self.remaining()
        if remaining is None:
            parts.append('Remaining: estimating…')
        elif remaining:
            parts.append(f'Remaining: about {readable_time(remaining)}')
        return '    '.join(parts)


def readable_time(seconds):
    """65 is 1:05, and 3665 is 1:01:05"""
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'
