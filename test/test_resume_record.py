import pathlib

import pytest

from src import resume_record
from src.resume_record import ResumeRecord

FILE = ('bucket', 'folder/é.bin', 1000, 'abc')


@pytest.fixture
def saved():
    record = ResumeRecord(*FILE)
    record.start('upload1', 100)
    record.add(2, {'ETag': '"two"'})
    record.add(1, {'ETag': '"one"', 'ChecksumCRC32': 'c'})
    return record


def test_nothing_saved():
    assert not ResumeRecord(*FILE).load()


def test_load(saved):
    record = ResumeRecord(*FILE)
    assert record.load()
    assert (record.upload_id, record.part_size) == ('upload1', 100)
    assert record.parts == {1: {'ETag': '"one"', 'ChecksumCRC32': 'c'}, 2: {'ETag': '"two"'}}


@pytest.mark.parametrize('position, value', [(0, 'other'), (1, 'other'), (2, 999), (3, 'def')])
def test_other_files_do_not_match(saved, position, value):
    other = list(FILE)
    other[position] = value
    record = ResumeRecord(*other)
    assert not record.load() and record.parts == {}


def test_line_that_was_only_partly_written(saved):
    with open(saved.path, 'a', encoding='utf-8') as f:
        f.write('{"number": 3, "resu')
    record = ResumeRecord(*FILE)
    assert record.load() and sorted(record.parts) == [1, 2]
    record.add(3, {'ETag': '"three"'})  # must not end up on the damaged line
    again = ResumeRecord(*FILE)
    assert again.load() and sorted(again.parts) == [1, 2, 3]


@pytest.mark.parametrize('content', ['', 'nonsense', '[]', '{}'])
def test_damaged_record_is_ignored(saved, content):
    pathlib.Path(saved.path).write_text(content)
    assert not ResumeRecord(*FILE).load()


def test_starting_again_forgets_the_parts(saved):
    saved.start('upload2', 200)
    record = ResumeRecord(*FILE)
    assert record.load() and record.upload_id == 'upload2' and record.parts == {}


def test_delete(saved):
    saved.delete()
    saved.delete()
    assert not ResumeRecord(*FILE).load()


def test_file_without_md5_is_not_recorded():
    record = ResumeRecord('bucket', 'key', 1000, '')
    record.start('upload1', 100)
    record.add(1, {'ETag': '"one"'})
    assert record.parts and not pathlib.Path('tmp/resume').exists()
    assert not ResumeRecord('bucket', 'key', 1000, '').load()


def test_upload_goes_on_if_the_record_cannot_be_saved(monkeypatch):
    def refuse(*args, **kwargs):
        raise PermissionError('read-only')
    monkeypatch.setattr(resume_record.os, 'makedirs', refuse)
    record = ResumeRecord(*FILE)
    record.start('upload1', 100)
    record.add(1, {'ETag': '"one"'})
    assert sorted(record.parts) == [1]
