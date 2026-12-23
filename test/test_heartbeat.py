import threading

import pytest

from src.errors import UploaderError
from src.heartbeat import Heartbeat


class Hub:
    def __init__(self, error=None):
        self.error = error
        self.beats = 0
        self.enough = threading.Event()

    def update_batch(self, batch_id, uploading):
        assert batch_id == 'B' and uploading is True
        self.beats += 1
        if self.beats >= 3:
            self.enough.set()
        if self.error:
            raise self.error


@pytest.mark.parametrize('error', [None, UploaderError('offline')])
def test_beats_until_the_end(error):
    hub = Hub(error)
    heartbeat = Heartbeat(hub, 'B', 0.001)
    with heartbeat:
        assert hub.enough.wait(5), 'the heartbeat stopped early'
    assert not heartbeat.thread.is_alive()


def test_stops_after_an_error_in_the_upload():
    heartbeat = Heartbeat(Hub(), 'B', 300)
    with pytest.raises(RuntimeError):
        with heartbeat:
            raise RuntimeError('upload failed')
    assert not heartbeat.thread.is_alive()
