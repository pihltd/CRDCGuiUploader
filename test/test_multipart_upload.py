import pytest
from conftest import md5, s3_error

from src import multipart_upload
from src.constants import MB, PART_SIZE
from src.multipart_upload import MultipartUpload, discard_upload, part_size_for
from src.resume_record import ResumeRecord

DATA = bytes(range(256)) * 2  # six parts, the last one is shorter


jumps = []  # progress of the last upload that was reported without sending anything


@pytest.fixture
def upload(s3, tmp_path, small_parts):
    """Returns a function that uploads DATA and returns the progress that was reported."""
    path = tmp_path / 'data.bin'
    path.write_bytes(DATA)

    def start(on_bytes=None):
        progress = []
        jumps.clear()

        def report(count, jump=False):
            progress.append(count)
            if jump:
                jumps.append(count)
            if on_bytes:
                on_bytes(sum(progress))
        MultipartUpload(s3, 'b', 'k', str(path), len(DATA), md5(DATA), {'ACL': 'x'}, report).run()
        return progress
    return start


def interrupted(upload, s3, part=4):
    s3.part_errors[part] = [RuntimeError('network')]
    with pytest.raises(RuntimeError, match='network'):
        upload()
    s3.sent_parts.clear()


def test_new_upload(upload, s3):
    progress = upload()
    assert s3.objects['b', 'k'] == DATA and sum(progress) == len(DATA)
    assert min(progress) > 0  # reading a part for its checksum is not counted
    assert s3.sent_parts == [1, 2, 3, 4, 5, 6]
    assert not ResumeRecord('b', 'k', len(DATA), md5(DATA)).load()  # nothing left to resume


def test_continues_after_an_error(upload, s3):
    interrupted(upload, s3)
    progress = upload()
    assert s3.sent_parts == [4, 5, 6] and len(s3.created) == 1
    assert s3.objects['b', 'k'] == DATA
    assert progress[0] == 300 and sum(progress) == len(DATA)
    assert jumps == [300]


def test_continues_when_only_the_last_step_is_missing(upload, s3, monkeypatch):
    real = s3.complete_multipart_upload

    def fail(**kwargs):
        raise RuntimeError('network')
    monkeypatch.setattr(s3, 'complete_multipart_upload', fail)
    with pytest.raises(RuntimeError):
        upload()
    s3.sent_parts.clear()
    monkeypatch.setattr(s3, 'complete_multipart_upload', real)
    upload()
    assert s3.sent_parts == [] and s3.objects['b', 'k'] == DATA


def test_starts_again_if_s3_removed_the_upload(upload, s3):
    interrupted(upload, s3)
    s3.multipart.clear()
    progress = upload()
    assert s3.sent_parts == [1, 2, 3, 4, 5, 6] and len(s3.created) == 2
    assert s3.objects['b', 'k'] == DATA and sum(progress) == len(DATA)


def test_starts_again_if_s3_lost_a_part(upload, s3):
    interrupted(upload, s3)
    s3.multipart['upload1'][2] = b'damaged'
    progress = upload()
    assert s3.sent_parts == [4, 5, 6, 1, 2, 3, 4, 5, 6]
    assert jumps == [300, -len(DATA)]
    assert s3.objects['b', 'k'] == DATA and sum(progress) == len(DATA)


def test_progress_is_kept_if_access_is_refused(upload, s3, monkeypatch):
    interrupted(upload, s3)
    real = s3.create_multipart_upload

    def refuse(**kwargs):
        raise s3_error('AccessDenied', 'CreateMultipartUpload')
    monkeypatch.setattr(s3, 'create_multipart_upload', refuse)
    s3.part_errors[4] = [s3_error('AccessDenied', 'UploadPart')]
    with pytest.raises(type(s3_error('x'))):
        upload()
    monkeypatch.setattr(s3, 'create_multipart_upload', real)
    s3.sent_parts.clear()
    upload()
    assert s3.sent_parts == [4, 5, 6]


def test_starts_again_if_the_earlier_upload_belongs_to_others(upload, s3):
    interrupted(upload, s3)
    s3.part_errors[4] = [s3_error('AccessDenied', 'UploadPart')]
    progress = upload()
    assert len(s3.created) == 2 and s3.completed == ['upload2']
    assert s3.objects['b', 'k'] == DATA and sum(progress) == len(DATA)


def test_new_upload_does_not_start_twice(upload, s3):
    s3.part_errors[1] = [s3_error('AccessDenied', 'UploadPart')]
    with pytest.raises(type(s3_error('x'))):
        upload()
    assert len(s3.created) == 1


def test_stopping_keeps_finished_parts(upload, s3):
    class Stopped(Exception):
        pass

    def stop(done):
        if done > 250:
            raise Stopped
    with pytest.raises(Stopped):
        upload(stop)
    assert s3.sent_parts == [1, 2]
    upload()
    assert s3.sent_parts == [1, 2, 3, 4, 5, 6]


def test_discard(upload, s3):
    target = 'b', 'k', len(DATA), md5(DATA)
    assert not discard_upload(s3, *target)
    interrupted(upload, s3)
    assert discard_upload(s3, *target) and s3.multipart == {}
    assert not ResumeRecord(*target).load()


def test_discard_when_s3_already_removed_it(upload, s3):
    interrupted(upload, s3)
    s3.multipart.clear()
    target = 'b', 'k', len(DATA), md5(DATA)
    assert discard_upload(s3, *target) and not ResumeRecord(*target).load()


def test_several_parts_at_once(upload, s3, monkeypatch):
    monkeypatch.setattr(multipart_upload, 'PARALLEL_PARTS', 4)
    interrupted(upload, s3, part=2)
    assert sum(upload()) == len(DATA)
    assert s3.objects['b', 'k'] == DATA and 2 in s3.sent_parts


@pytest.mark.parametrize('size, expected', [
    (PART_SIZE, PART_SIZE), (10_000 * PART_SIZE, PART_SIZE), (10_000 * PART_SIZE + 1, PART_SIZE + MB),
    (5 * 1024 ** 4, 525 * MB),
])
def test_part_size(size, expected):
    assert part_size_for(size) == expected
    assert size <= 10_000 * expected
