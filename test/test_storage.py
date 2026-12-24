from datetime import datetime, timedelta, timezone

import pytest
from botocore.exceptions import ClientError
from conftest import s3_error

from src import storage
from src.errors import UploaderError
from src.storage import Storage


class Hub:
    def __init__(self, expiration='2099-01-01T00:00:00.000Z'):
        self.calls = 0
        self.expiration = expiration

    def credentials(self):
        self.calls += 1
        return {'accessKeyId': f'key{self.calls}', 'secretAccessKey': 'secret', 'sessionToken': 'token',
                'expiration': self.expiration}


@pytest.fixture
def created(monkeypatch, s3):
    """The credentials that Storage gives to boto3."""
    credentials = []

    class Session:
        def __init__(self, botocore_session):
            credentials.append(botocore_session._credentials)

        def client(self, service, config):
            assert service == 's3'
            return s3
    monkeypatch.setattr(storage.boto3, 'Session', Session)
    return credentials


def upload(store, path, name='a.txt', size=None):
    progress = []
    store.upload(str(path), 'b', 'k/' + name, path.stat().st_size if size is None else size, name, progress.append)
    return progress


def test_uses_data_hub_credentials(created, monkeypatch):
    seen = []
    real = storage.RefreshableCredentials.create_from_metadata

    def create(metadata, refresh_using, method):
        seen.append((metadata, refresh_using))
        return real(metadata=metadata, refresh_using=refresh_using, method=method)
    monkeypatch.setattr(storage.RefreshableCredentials, 'create_from_metadata', create)
    hub = Hub()
    Storage(hub)
    metadata, refresh = seen[0]
    assert metadata == {'access_key': 'key1', 'secret_key': 'secret', 'token': 'token',
                        'expiry_time': '2099-01-01T00:00:00.000Z'}
    assert len(created) == 1 and hub.calls == 1
    assert refresh()['access_key'] == 'key2'  # boto3 calls this before they expire


def test_missing_expiration_means_an_hour(created):
    expiry = datetime.fromisoformat(Storage(Hub(expiration=None))._fetch()['expiry_time'])
    assert timedelta(minutes=59) < expiry - datetime.now(timezone.utc) <= timedelta(hours=1)


def test_upload(created, s3, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'x' * 250)
    assert sum(upload(Storage(Hub()), path)) == 250
    assert s3.objects['b', 'k/a.txt'] == b'x' * 250


def test_upload_sends_owner_and_file_name(created, s3, tmp_path, monkeypatch):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'x')
    sent = {}
    real = s3.upload_file
    monkeypatch.setattr(s3, 'upload_file', lambda *a, **k: (sent.update(k), real(*a, **k)))
    upload(Storage(Hub()), path)
    assert sent['ExtraArgs'] == {'ACL': 'bucket-owner-full-control',
                                 'ContentDisposition': 'attachment; filename="a.txt"'}


def test_only_large_files_are_uploaded_in_parts(created, s3, tmp_path, small_parts):
    path = tmp_path / 'a.txt'
    for size, uploads_in_parts in ((99, 0), (100, 1)):
        path.write_bytes(b'x' * size)
        assert sum(upload(Storage(Hub()), path)) == size
        assert len(s3.completed) == uploads_in_parts
        assert s3.objects['b', 'k/a.txt'] == b'x' * size
    assert s3.created == [{'Bucket': 'b', 'Key': 'k/a.txt', 'ACL': 'bucket-owner-full-control',
                           'ContentDisposition': 'attachment; filename="a.txt"', 'ChecksumAlgorithm': 'CRC32'}]


def test_progress_handlers_are_registered(created, s3):
    Storage(Hub())
    events = s3.meta.events
    assert events.register_first.call_args.args == ('request-created.s3', storage.signal_not_transferring)
    assert events.register_last.call_args.args == ('request-created.s3', storage.signal_transferring)


def test_empty_file(created, s3, tmp_path):
    path = tmp_path / 'a.txt'
    path.touch()
    upload(Storage(Hub()), path)
    assert s3.objects['b', 'k/a.txt'] == b''


def test_wrong_size_afterwards_is_an_error(created, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'x' * 10)
    with pytest.raises(UploaderError, match='10 bytes instead of 11'):
        upload(Storage(Hub()), path, size=11)


def test_unreadable_size_is_not_an_error(created, s3, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'x')
    s3.can_read_sizes = False
    upload(Storage(Hub()), path)
    assert s3.uploads == ['k/a.txt']


def test_s3_errors_are_passed_on(created, s3, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'x')
    s3.errors['a.txt'] = [s3_error('AccessDenied')]
    with pytest.raises(ClientError):
        upload(Storage(Hub()), path)
