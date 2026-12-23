import os

import pytest

from src import helpers
from src.helpers import readable_size, remove_file


@pytest.mark.parametrize('size, expected', [
    (0, '0 bytes'), (1023, '1023 bytes'), (1024, '1.0 KB'), (1536 * 1024, '1.5 MB'),
    (5 * 1024 ** 3, '5.0 GB'), (2 * 1024 ** 4, '2.0 TB'),
])
def test_readable_size(size, expected):
    assert readable_size(size) == expected


def test_remove_file(tmp_path):
    path = tmp_path / 'a'
    path.touch()
    remove_file(path)
    remove_file(path)  # it is fine if the file is already gone
    assert not path.exists()


def test_remove_file_waits_for_a_locked_file(monkeypatch):
    attempts, waits = [], []

    def locked(path):
        attempts.append(path)
        if len(attempts) < 3:
            raise PermissionError('in use')
    monkeypatch.setattr(os, 'remove', locked)
    monkeypatch.setattr(helpers.time, 'sleep', waits.append)
    remove_file('a')
    assert len(attempts) == 3 and waits == [0, 1, 5]


def test_remove_file_gives_up_quietly(monkeypatch):
    def locked(_path):
        raise PermissionError('in use')
    monkeypatch.setattr(os, 'remove', locked)
    monkeypatch.setattr(helpers.time, 'sleep', lambda _seconds: None)
    remove_file('a')
