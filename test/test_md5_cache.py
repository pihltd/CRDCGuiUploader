import os

from src.md5_cache import Md5Cache


def test_remembers_between_runs(tmp_path):
    path = tmp_path / 'é,1.bin'
    path.write_bytes(b'x')
    cache = Md5Cache()
    cache.entries[Md5Cache.key(path)] = 'abc'
    cache.save()
    assert Md5Cache().entries == {Md5Cache.key(path): 'abc'}


def test_changed_files_are_not_recognized(tmp_path):
    path = tmp_path / 'a.bin'
    path.write_bytes(b'x')
    before = Md5Cache.key(path)
    os.utime(path, (1, 1))
    touched = Md5Cache.key(path)
    path.write_bytes(b'xy')
    os.utime(path, (1, 1))
    assert len({before, touched, Md5Cache.key(path)}) == 3


def test_damaged_cache_is_ignored():
    os.makedirs('tmp/md5')
    with open('tmp/md5/md5_cache.csv', 'wb') as f:
        f.write(b'something,else\n1,2\n')
    assert Md5Cache().entries == {}
