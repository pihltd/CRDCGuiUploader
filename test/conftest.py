"""Shared fixtures. Nothing here or in the tests uses the network or a real account."""
import hashlib
import os
import re
import threading
from unittest.mock import MagicMock

import pytest
import yaml
from botocore.exceptions import ClientError

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')  # test the window without a screen

from src import multipart_upload, storage, upload_job
from src.errors import UploaderError
from src.settings import load_settings
from src.storage import Storage
from src.upload_job import UploadJob

UUID = 'c9bf9e57-1685-4c89-bafb-ff5af830be8'  # add one digit to get a valid UUID


def s3_error(code, operation='PutObject'):
    return ClientError({'Error': {'Code': code, 'Message': 'test'}}, operation)


class FakeS3:
    """Keeps objects in a dictionary: {(bucket, key): bytes}"""

    def __init__(self):
        self.objects = {}
        self.uploads = []  # keys in the order they were uploaded
        self.errors = {}  # file name: list of exceptions to raise, one per attempt
        self.can_read_sizes = True
        self.meta = MagicMock()
        self.multipart = {}  # upload ID: {part number: bytes}
        self.sent_parts = []
        self.part_errors = {}  # part number: list of exceptions to raise, one per attempt
        self.created = []  # arguments of each new multipart upload
        self.completed = []
        self.abort_error = None
        self.lock = threading.Lock()

    def head_object(self, Bucket, Key):
        if not self.can_read_sizes:
            raise s3_error('403', 'HeadObject')
        if (Bucket, Key) not in self.objects:
            raise s3_error('404', 'HeadObject')
        return {'ContentLength': len(self.objects[Bucket, Key])}

    def upload_file(self, path, bucket, key, Config, Callback, ExtraArgs):
        pending = self.errors.get(key.rsplit('/', 1)[-1])
        if pending:
            raise pending.pop(0)
        with open(path, 'rb') as f:
            data = f.read()
        for start in range(0, len(data), 100):
            Callback(len(data[start:start + 100]))
        self.objects[bucket, key] = data
        self.uploads.append(key)

    def create_multipart_upload(self, **kwargs):
        self.created.append(kwargs)
        upload_id = f'upload{len(self.created)}'
        self.multipart[upload_id] = {}
        return {'UploadId': upload_id}

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body, ChecksumAlgorithm):
        if UploadId not in self.multipart:
            raise s3_error('NoSuchUpload', 'UploadPart')
        Body.read()  # boto3 can read a part before sending it, to calculate its checksum
        Body.seek(0)
        Body.signal_transferring()
        data = b''
        while chunk := Body.read(10):
            data += chunk
        with self.lock:
            if self.part_errors.get(PartNumber):
                raise self.part_errors[PartNumber].pop(0)
            self.sent_parts.append(PartNumber)
            self.multipart[UploadId][PartNumber] = data
        return {'ETag': f'"{md5(data)}"', 'ChecksumCRC32': f'crc{PartNumber}'}

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        if self.abort_error:
            raise self.abort_error
        if self.multipart.pop(UploadId, None) is None:
            raise s3_error('NoSuchUpload', 'AbortMultipartUpload')

    def complete_multipart_upload(self, Bucket, Key, UploadId, MultipartUpload):
        if UploadId not in self.multipart:
            raise s3_error('NoSuchUpload', 'CompleteMultipartUpload')
        stored = self.multipart[UploadId]
        numbers = [p['PartNumber'] for p in MultipartUpload['Parts']]
        assert numbers == sorted(numbers)
        for part in MultipartUpload['Parts']:
            assert part['ChecksumCRC32'] == f'crc{part["PartNumber"]}'
            if part['ETag'] != f'"{md5(stored.get(part["PartNumber"], b""))}"':
                raise s3_error('InvalidPart', 'CompleteMultipartUpload')
        self.objects[Bucket, Key] = b''.join(stored[n] for n in numbers)
        self.uploads.append(Key)
        self.completed.append(UploadId)
        del self.multipart[UploadId]

    def download_file(self, bucket, key, path, Callback):
        with open(path, 'wb') as f:
            f.write(self.objects[bucket, key])
        Callback(len(self.objects[bucket, key]))

    def get_paginator(self, _operation):
        return self

    def paginate(self, Bucket, Prefix, Delimiter):
        keys = [k for b, k in self.objects if b == Bucket and k.startswith(Prefix)
                and Delimiter not in k[len(Prefix):]]
        yield {'Contents': [{'Key': k} for k in keys]}


class FakeHub:
    """Stands in for DataHub and records what it is told."""

    def __init__(self):
        self.version = '4.3'
        self.config = {'id_field': 'file_id', 'name_field': 'file_name', 'size_field': 'file_size',
                       'md5_field': 'md5sum', 'omit_DCF_prefix': False, 'heartbeat_interval': 300}
        self.fail = set()  # names of methods that should raise an error
        self.batches = []  # (type, names)
        self.results = {}  # batch id: {name: (succeeded, errors, skipped)}

    def _check(self, method):
        if method in self.fail:
            raise UploaderError(f'{method} refused')

    def expected_version(self):
        self._check('expected_version')
        return self.version

    def file_config(self):
        self._check('file_config')
        return self.config

    def create_batch(self, upload_type, names):
        self._check('create_batch')
        self.batches.append((upload_type, names))
        return {'_id': f'batch{len(self.batches)}', 'bucketName': 'hub', 'filePrefix': f'sub/{upload_type}/',
                'files': [{'fileName': n, 'fileID': f'dg.4DFC/{UUID}{i}'} for i, n in enumerate(names)]}

    def update_batch(self, batch_id, files=(), uploading=False):
        if uploading:
            return
        self._check('update_batch')
        assert batch_id not in self.results, 'a batch should only be finished once'
        self.results[batch_id] = {name: (ok, errors, skipped) for name, ok, errors, skipped in files}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Work in an empty folder, and fail instead of using the network."""
    def no_network(*args, **kwargs):
        raise AssertionError('a test tried to use the network')

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('requests.post', no_network)
    monkeypatch.setattr('boto3.client', no_network)


@pytest.fixture
def small_parts(monkeypatch):
    """Upload files of 100 bytes or more in parts of 100 bytes, one at a time."""
    monkeypatch.setattr(multipart_upload, 'PART_SIZE', 100)
    monkeypatch.setattr(multipart_upload, 'PARALLEL_PARTS', 1)
    monkeypatch.setattr(storage, 'PART_SIZE', 100)


@pytest.fixture
def s3():
    return FakeS3()


@pytest.fixture
def hub():
    return FakeHub()


def md5(data):
    return hashlib.md5(data).hexdigest()


class Project:
    """A folder with data files, a manifest and a configuration file."""

    def __init__(self, root):
        self.root = root
        self.data = root / 'data'
        self.data.mkdir()
        self.manifest = root / 'manifest' / 'files.tsv'
        self.manifest.parent.mkdir()
        self.config = {'api-url': 'https://hub.test/graphql', 'token': 'secret-token-1234', 'submission': 'S1',
                       'type': 'data file', 'data': str(self.data), 'manifest': str(self.manifest)}
        self.columns = ['type', 'file_name', 'file_size', 'md5sum']
        self.rows = []

    def add(self, name, content=None, **changes):
        """Create a data file and its manifest row. changes replaces values in the row."""
        content = f'content of {name} '.encode() * 50 if content is None else content
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.rows.append({'type': 'file', 'file_name': name, 'file_size': str(len(content)),
                          'md5sum': md5(content), **changes})
        return path

    def write_tsv(self, path, columns, rows):
        lines = [columns] + [[row.get(c, '') for c in columns] for row in rows]
        path.write_text(''.join('\t'.join(line) + '\n' for line in lines), encoding='utf-8')

    def save(self):
        """Write the manifest and the configuration file. Returns the configuration's path."""
        self.write_tsv(self.manifest, self.columns, self.rows)
        path = self.root / 'config.yml'
        path.write_text(yaml.safe_dump({'Config': self.config}), encoding='utf-8')
        return str(path)


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


class Run:
    """The outcome of an upload, and the progress it reported."""

    def __init__(self):
        self.job = self.result = None
        self.file_events, self.counts = [], []


@pytest.fixture
def run(project, hub, s3, monkeypatch):
    """Returns a function that runs an upload of the project against the fakes."""
    monkeypatch.setattr(upload_job, 'DataHub', lambda _settings: hub)
    monkeypatch.setattr(Storage, 'connect', lambda storage: setattr(storage, 'client', s3))
    monkeypatch.setattr('boto3.client', lambda _service: s3)  # the user's own bucket

    def start(on_file=None):
        settings, _rows, problems = load_settings(project.save())
        assert not problems
        outcome = Run()

        def file_event(*event):
            outcome.file_events.append(event)
            if on_file:
                on_file(outcome.job, *event)

        outcome.job = UploadJob(settings, file_event, lambda *count: outcome.counts.append(count))
        outcome.result = outcome.job.run()
        return outcome
    return start


def read_rows(path):
    lines = [re.split('\t', line) for line in path.read_text(encoding='utf-8').splitlines()]
    return [dict(zip(lines[0], line)) for line in lines[1:]]
