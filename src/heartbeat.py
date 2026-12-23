"""Keeps a batch marked as active during an upload."""
import threading

from .constants import log
from .errors import UploaderError


class Heartbeat:
    """Regularly tells Data Hub that a batch is still being uploaded."""

    def __init__(self, hub, batch_id, interval):
        self.hub, self.batch_id, self.interval = hub, batch_id, interval
        self.stopped = threading.Event()
        # A daemon thread can't keep the program running after an error
        self.thread = threading.Thread(target=self._beat, name='heartbeat', daemon=True)

    def _beat(self):
        while not self.stopped.is_set():
            try:
                self.hub.update_batch(self.batch_id, uploading=True)
            except UploaderError as e:
                log.warning(f'Heartbeat: {e}')
            self.stopped.wait(self.interval)

    def __enter__(self):
        self.thread.start()

    def __exit__(self, *exc):
        # Wait, so that a late heartbeat can't arrive after the final result
        self.stopped.set()
        self.thread.join()
