import pytest

from src.transfer_timer import TransferTimer, readable_time


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def send(timer, clock, seconds, speed):
    for _ in range(seconds):
        clock.now += 1
        timer.add(speed)


def test_steady_speed(clock):
    timer = TransferTimer(1000, clock)
    send(timer, clock, 10, 20)
    assert timer.elapsed() == 10
    assert timer.remaining() == pytest.approx(40)
    assert timer.text() == 'Elapsed: 0:10    Remaining: about 0:40'


def test_no_estimate_at_the_very_start(clock):
    timer = TransferTimer(1000, clock)
    send(timer, clock, 2, 20)
    assert timer.remaining() is None
    assert timer.text() == 'Elapsed: 0:02    Remaining: estimating…'


def test_estimate_follows_a_change_of_speed(clock):
    timer = TransferTimer(100_000, clock)
    send(timer, clock, 60, 1000)
    send(timer, clock, 31, 100)
    assert timer.remaining() == pytest.approx((100_000 - 63_100) / 100)


def test_estimate_grows_and_then_stops_when_nothing_is_sent(clock):
    timer = TransferTimer(1000, clock)
    send(timer, clock, 10, 20)
    clock.now += 10
    assert timer.remaining() == pytest.approx(80)
    clock.now += 60
    assert timer.remaining() is None
    assert timer.elapsed() == 80


def test_resuming_does_not_make_it_look_fast(clock):
    timer = TransferTimer(1000, clock)
    timer.add(500, jump=True)
    send(timer, clock, 10, 10)
    assert timer.remaining() == pytest.approx(40)


def test_starting_again(clock):
    timer = TransferTimer(1000, clock)
    timer.add(500, jump=True)
    send(timer, clock, 10, 10)
    timer.add(-600, jump=True)
    assert timer.remaining() == pytest.approx(100)


def test_finished(clock):
    timer = TransferTimer(100, clock)
    send(timer, clock, 5, 20)
    assert timer.remaining() == 0
    assert timer.text() == 'Elapsed: 0:05'


def test_empty_file(clock):
    assert TransferTimer(0, clock).text() == 'Elapsed: 0:00'


def test_many_small_steps_use_little_memory(clock):
    timer = TransferTimer(10 ** 9, clock)
    for _ in range(20_000):
        clock.now += 0.01
        timer.add(10)
    assert len(timer.samples) < 70
    assert timer.remaining() == pytest.approx((10 ** 9 - 200_000) / 1000, rel=0.02)


@pytest.mark.parametrize('seconds, expected', [
    (0, '0:00'), (9.4, '0:09'), (59.6, '1:00'), (65, '1:05'), (3599.6, '1:00:00'), (90061, '25:01:01'),
])
def test_readable_time(seconds, expected):
    assert readable_time(seconds) == expected
