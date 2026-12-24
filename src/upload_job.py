"""The steps of an upload: validate, upload, then submit the final manifest."""
import hashlib
import os
import re
import threading
import uuid
import zipfile
from collections import deque

import boto3

from .constants import (
    CANCELLED, DATA_FILE, FAILED, ID_PREFIX, INTERNAL_NAME, MB, METADATA, PARTIAL, S3_SCHEME, SUCCESS,
    UPLOADER_VERSION, WORK_DIR, log,
)
from .data_hub import DataHub
from .errors import UploadCancelled, UploaderError
from .file_item import FileItem, flat_name, is_file_id, name_problems
from .heartbeat import Heartbeat
from .helpers import readable_size, remove_file, time_stamp
from .md5_cache import Md5Cache
from .multipart_upload import discard_upload
from .result import Result
from .s3_tools import EXPIRED_CODES, explain, object_size, split_s3_url
from .storage import Storage
from .transfer_timer import TransferTimer
from .tsv_files import final_name, read_tsv, write_tsv


class UploadJob:
    """One upload run. Does not depend on the window.

    on_file(action, name, permille)      progress of the current file, 0 to 1000
    on_count(uploaded, failed, total)    number of files finished so far
    """

    def __init__(self, settings, on_file, on_count):
        self.settings = settings
        self.on_file, self.on_count = on_file, on_count
        self.hub = DataHub(settings)
        self.md5_cache = Md5Cache()
        self.files = []
        self.notes = []  # problems that don't stop the upload
        self.source = None  # S3 client for data that is already in S3
        self.download_dir = os.path.join(WORK_DIR, 'download', f'{time_stamp()}-{uuid.uuid4().hex[:6]}')
        self.timer = None  # TransferTimer of the current file, which the window reads
        self.storage = None  # set when uploading begins
        self._cancel = threading.Event()
        self._discard = False
        self._last = None

    # ----------------------------------------------------- progress and stopping

    def cancel(self, discard=False):
        """Stop as soon as possible. discard also deletes the parts of unfinished files from
        S3. Without it, they are kept and the next upload continues from there."""
        self._discard = discard
        self._cancel.set()

    @property
    def has_started_uploading(self):
        return self.storage is not None

    def check_cancelled(self):
        if self._cancel.is_set():
            raise UploadCancelled()

    def track(self, action, name, size):
        """Start showing a file. Returns a function to call with each number of bytes done."""
        done = 0
        lock = threading.Lock()
        timer = self.timer = TransferTimer(size)

        def on_bytes(count, jump=False):  # boto3 calls this from several threads at once
            nonlocal done
            self.check_cancelled()
            timer.add(count, jump)
            with lock:
                done += count  # negative when boto3 sends a part again
                state = action, name, max(0, min(1000, done * 1000 // size)) if size else 1000
                if state != self._last:  # a large file causes thousands of calls
                    self._last = state
                    self.on_file(*state)

        self._last = None
        on_bytes(0)
        return on_bytes

    def report_count(self, final=False):
        uploaded = sum(f.succeeded for f in self.files)
        self.on_count(uploaded, len(self.files) - uploaded if final else 0, len(self.files))

    # ------------------------------------------------------------------- the run

    def run(self):
        try:
            return self._run()
        except UploadCancelled:
            return Result(CANCELLED, 'Nothing was uploaded.')
        except UploaderError as e:
            log.error(str(e))
            return Result(FAILED, f'{e}\nNothing was uploaded.')
        except Exception as e:
            log.exception('Unexpected error')
            return Result(FAILED, f'Unexpected error: {explain(e)[1]}')

    def _run(self):
        s = self.settings
        self.check_version()
        self.check_cancelled()
        config = self.hub.file_config()
        if not config.get('id_field'):
            raise UploaderError('Data Hub did not say which column holds the file IDs.')
        self.id_field = config['id_field']
        self.name_field = config.get('name_field') or 'file_name'
        self.size_field = config.get('size_field') or 'file_size'
        self.md5_field = config.get('md5_field') or 'md5sum'
        self.omit_prefix = bool(config.get('omit_DCF_prefix'))
        self.check_cancelled()

        if s.type == METADATA:
            self.find_metadata()
        else:
            self.read_manifest()
        self.report_count()
        if s.type == DATA_FILE:
            self.validate()
        invalid = sum(bool(f.errors) for f in self.files)
        if invalid:
            self.report_count(final=True)
            return Result(FAILED, f'{invalid} of {len(self.files)} file(s) failed validation. '
                                  'Nothing was uploaded.', self.write_report())
        if s.dryrun:
            return Result(SUCCESS, f'Dry run: {len(self.files)} file(s) passed validation. Nothing was uploaded.')

        batch = self.hub.create_batch(s.type, [f.upload_name for f in self.files])
        log.info(f'Created batch {batch["_id"]}')
        cancelled = False
        stopped_by = None
        try:
            storage = self.storage = Storage(self.hub)
            with Heartbeat(self.hub, batch['_id'], config.get('heartbeat_interval') or 300):
                self.upload_all(storage, batch)
                if s.type == DATA_FILE and any(f.succeeded for f in self.files):
                    self.check_cancelled()
                    self.submit_manifest(storage, batch)
        except UploadCancelled:
            cancelled, stopped_by = True, 'The upload was stopped.'
            if self._discard:
                self.discard_unfinished(batch)
        except Exception as e:
            stopped_by = explain(e)[1]
            log.exception(f'The upload was stopped by an error: {stopped_by}')
            self.notes.append(stopped_by)
        for f in self.files:
            if not f.succeeded and stopped_by and not f.errors:
                f.errors.append(stopped_by)
        try:  # always close the batch, whatever happened
            self.hub.update_batch(batch['_id'], [
                (f.upload_name, f.succeeded, f.errors, f.skipped) for f in self.files])
        except UploaderError as e:
            log.error(str(e))
            self.notes.append(f'{e}. The batch may not show as finished.')
        self.report_count(final=not cancelled)
        return self.summarize(cancelled)

    def check_version(self):
        expected = str(self.hub.expected_version())
        try:
            theirs = [int(n) for n in expected.split('.')[:2]]
            ours = [int(n) for n in UPLOADER_VERSION.split('.')]
        except ValueError:
            log.warning(f'Data Hub gave an uploader version that is not a number: {expected}')
            return
        if theirs[0] > ours[0]:
            raise UploaderError(f'Data Hub now requires uploader version {expected}. '
                                f'This program works like version {UPLOADER_VERSION} and has to be updated.')
        if theirs > ours:
            log.warning(f'Data Hub recommends uploader version {expected}. '
                        f'This program works like version {UPLOADER_VERSION}.')

    def summarize(self, cancelled):
        uploaded = sum(f.succeeded for f in self.files)
        skipped = sum(f.skipped for f in self.files)
        text = f'{uploaded} of {len(self.files)} file(s) uploaded'
        text += f' ({skipped} already in storage).' if skipped else '.'
        text = '\n'.join([text] + self.notes)
        if cancelled:
            status = CANCELLED
        elif not uploaded:
            status = FAILED
        else:
            status = PARTIAL if uploaded < len(self.files) or self.notes else SUCCESS
        return Result(status, text, self.write_report())

    def write_report(self):
        path = os.path.abspath(os.path.join(WORK_DIR, f'upload-report-{time_stamp()}.tsv'))
        rows = [{'file_name': f.name, INTERNAL_NAME: f.upload_name, 'fileID': f.file_id,
                 'file_size': f.size, 'md5sum': f.md5, 'succeeded': f.succeeded,
                 'skipped': f.skipped, 'errors': '; '.join(f.errors)} for f in self.files]
        try:
            os.makedirs(WORK_DIR, exist_ok=True)
            write_tsv(path, list(rows[0]), rows)
        except OSError as e:
            log.error(f'Could not write the report: {e}')
            return None
        return path

    # ------------------------------------------------------------ finding files

    def find_metadata(self):
        folder = self.settings.data
        names = sorted(n for n in os.listdir(folder)
                       if n.endswith(('.txt', '.tsv')) and os.path.isfile(os.path.join(folder, n)))
        if not names:
            raise UploaderError(f'There are no .tsv or .txt files in {folder}')
        for name in names:
            path = os.path.join(folder, name)
            self.files.append(FileItem(name, path, os.path.getsize(path)))

    def open_source(self):
        """S3 client for the user's own bucket, with the AWS credentials set up on this computer."""
        if not self.source:
            self.source = boto3.client('s3')
        return self.source

    def download(self, bucket, key, path):
        size = object_size(self.open_source(), bucket, key)
        if size is None:
            raise UploaderError(f'{S3_SCHEME}{bucket}/{key} does not exist or cannot be read')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            self.source.download_file(bucket, key, path,
                                      Callback=self.track('Downloading', os.path.basename(key), size))
        except Exception as e:
            self.check_cancelled()
            raise UploaderError(f'Could not download {key}: {explain(e)[1]}') from e

    def local_copy(self, path):
        """Download a manifest if it is in S3. Returns where it is on this computer."""
        if not path.startswith(S3_SCHEME):
            return path
        bucket, key = split_s3_url(path)
        local = os.path.join(self.download_dir, os.path.basename(key))
        self.download(bucket, key, local)
        return local

    def read_manifest(self):
        s = self.settings
        self.manifest_path = self.local_copy(s.manifest)
        self.columns, self.rows = read_tsv(self.manifest_path)
        missing = [c for c in (self.name_field, self.size_field, self.md5_field) if c not in self.columns]
        if missing:
            raise UploaderError('The manifest is missing these columns: ' + ', '.join(missing))
        if not self.rows:
            raise UploaderError('The manifest does not list any files.')
        self.has_ids = self.id_field in self.columns
        if INTERNAL_NAME in self.columns:
            log.warning(f'The values in the {INTERNAL_NAME} column will be replaced by generated ones.')

        # A file can be on several lines, but is only uploaded once
        by_name, by_upload_name = {}, {}
        for number, row in enumerate(self.rows, start=1):
            name = row[self.name_field]
            size = row[self.size_field].replace(',', '')
            md5 = row[self.md5_field] = row[self.md5_field].lower()
            file_id = row.get(self.id_field, '')
            item = by_name.get(name)
            if item:
                if (item.md5, item.file_id) != (md5, file_id):
                    self.fail(item, f'Row {number}: "{name}" is listed more than once with different values')
                continue
            path = '' if s.data_in_s3 else os.path.join(s.data, name)
            item = by_name[name] = FileItem(name, path, int(size) if size.isdigit() else None, md5, file_id)
            self.files.append(item)

            if not name:
                self.fail(item, f'Row {number}: the file name is empty')
                continue
            for problem in name_problems(name):
                self.fail(item, f'Row {number}: the file name "{name}" {problem}')
            other = by_upload_name.setdefault(item.upload_name, item)
            if other is not item:
                self.fail(item, f'Row {number}: "{name}" and "{other.name}" would both be stored '
                                f'as "{item.upload_name}"')
            if item.size is None:
                self.fail(item, f'Row {number}: the size of "{name}" is missing or not a number')
            if not md5:
                self.fail(item, f'Row {number}: the MD5 of "{name}" is missing')
            if self.has_ids and not is_file_id(file_id, self.omit_prefix):
                example = ('' if self.omit_prefix else ID_PREFIX) + 'e041576e-3595-5c8b-b0b3-272bc7cb6aa8'
                self.fail(item, f'Row {number}: "{file_id}" is not a valid {self.id_field}. It should look like '
                                f'"{example}". Or remove the column to have IDs generated')

        self.archives = {}
        if s.archive_manifest and not s.bypass_archive_validation:
            columns, rows = read_tsv(self.local_copy(s.archive_manifest))
            missing = [c for c in ('archive_name', 'file_path', 'file_size', 'md5') if c not in columns]
            if missing:
                raise UploaderError('The archive manifest is missing these columns: ' + ', '.join(missing))
            for row in rows:
                members = self.archives.setdefault(row['archive_name'], {})
                members[row['file_path'].replace('\\', '/')] = row['file_size'].replace(',', ''), row['md5'].lower()

    @staticmethod
    def fail(item, message):
        log.error(message)
        item.errors.append(message)

    # --------------------------------------------------------------- validation

    def validate(self):
        try:
            for number, item in enumerate(self.files, start=1):
                self.check_cancelled()
                if item.errors:
                    continue
                if self.settings.data_in_s3:  # the MD5 is checked after downloading
                    bucket, key = self.source_location(item)
                    size = object_size(self.open_source(), bucket, key)
                    problem = 'does not exist in S3 or cannot be read' if size is None else \
                        self.size_problem(size, item.size)
                    problems = [problem] if problem else []
                else:
                    problems = self.content_problems(item, use_cache=True)
                for problem in problems:
                    self.fail(item, f'"{item.name}" {problem}')
                log.info(f'Checked {number} of {len(self.files)}: {item.name}')
        finally:
            self.md5_cache.save()

    def source_location(self, item):
        bucket, folder = split_s3_url(self.settings.data)
        name = item.name.replace('\\', '/')
        return bucket, f'{folder.rstrip("/")}/{name}' if folder.strip('/') else name

    @staticmethod
    def size_problem(actual, expected):
        return None if actual == expected else f'has {actual} bytes, but the manifest says {expected}'

    def content_problems(self, item, use_cache):
        """Compare a file on this computer with the manifest."""
        if not os.path.isfile(item.path):
            return [f'does not exist at {item.path}']
        problem = self.size_problem(os.path.getsize(item.path), item.size)
        if problem:
            return [problem]
        try:
            key = Md5Cache.key(item.path)
            md5 = self.md5_cache.entries.get(key) if use_cache else None
            if not md5:
                with open(item.path, 'rb') as f:
                    md5 = self.md5_of(f, item.name, item.size)
                if use_cache:
                    self.md5_cache.entries[key] = md5
        except OSError as e:
            return [f'could not be read: {e}']
        if md5 != item.md5:
            return [f'has MD5 {md5}, but the manifest says {item.md5}']
        if item.name.lower().endswith('.zip') and not self.settings.bypass_archive_validation:
            return self.zip_problems(item)
        return []

    def md5_of(self, stream, name, size):
        on_bytes = self.track('Checking', name, size)
        md5 = hashlib.md5()
        while chunk := stream.read(MB):
            md5.update(chunk)
            on_bytes(len(chunk))
        return md5.hexdigest()

    def zip_problems(self, item):
        """Compare the files inside a zip with the archive manifest, without unpacking it."""
        expected = self.archives.get(item.name)
        if not expected:
            return ['is a zip file, but the archive manifest does not list its contents']
        problems = []
        try:
            with zipfile.ZipFile(item.path, metadata_encoding='utf-8') as archive:
                members = {m.filename.replace('\\', '/'): m for m in archive.infolist() if not m.is_dir()}
                for name in members:
                    if name not in expected and not name.startswith('__MACOSX/') \
                            and not name.rsplit('/', 1)[-1].startswith('.DS_Store'):
                        log.warning(f'"{item.name}" contains {name}, which is not in the archive manifest')
                for name, (size, md5) in expected.items():
                    if name not in members:
                        problems.append(f'does not contain {name}')
                        continue
                    actual = members[name].file_size
                    if str(actual) != size:
                        problems.append(f'contains {name} with {actual} bytes, '
                                        f'but the archive manifest says {size or "nothing"}')
                        continue
                    with archive.open(members[name]) as f:
                        actual_md5 = self.md5_of(f, f'{item.name} › {name}', actual)
                    if actual_md5 != md5:
                        problems.append(f'contains {name} with MD5 {actual_md5}, '
                                        f'but the archive manifest says {md5 or "nothing"}')
        except UploadCancelled:
            raise
        except Exception as e:  # damaged, encrypted or unsupported
            problems.append(f'could not be checked as a zip file: {e}')
        return problems

    # ---------------------------------------------------------------- uploading

    def upload_all(self, storage, batch):
        queue = deque((item, self.settings.retries) for item in self.files)
        while queue:
            self.check_cancelled()
            item, attempts = queue.popleft()
            item.errors = []
            can_retry = True
            try:
                can_retry = self.upload_item(storage, batch, item, self.settings.overwrite)
            except Exception as e:
                self.check_cancelled()  # stopping also ends the transfer with an error
                code, reason = explain(e)
                item.errors = [reason]
                log.exception(f'Uploading "{item.name}" failed: {reason}')
                if code in EXPIRED_CODES:
                    storage.connect()
            if item.succeeded:
                self.report_count()
            elif can_retry and attempts > 1:
                log.info(f'"{item.name}" will be tried again. Attempts left: {attempts - 1}')
                queue.append((item, attempts - 1))

    @staticmethod
    def storage_key(batch, item):
        return f"{batch['filePrefix'].rstrip('/')}/{item.upload_name}"

    def discard_unfinished(self, batch):
        """Delete the parts of every file in this upload that isn't finished."""
        discarded = 0
        for item in self.files:
            if item.succeeded or not self.storage:
                continue
            try:
                discarded += discard_upload(self.storage.client, batch['bucketName'],
                                            self.storage_key(batch, item), item.size, item.md5)
            except Exception as e:
                reason = explain(e)[1]
                log.exception(f'The unfinished parts of "{item.name}" could not be deleted: {reason}')
                self.notes.append(f'The unfinished parts of "{item.name}" could not be deleted from storage: '
                                  f'{reason}')
        if discarded:
            self.notes.append(f'The unfinished parts of {discarded} file(s) were deleted from storage.')

    def upload_item(self, storage, batch, item, overwrite):
        """Upload one file. Returns False if it failed and trying again won't help."""
        bucket = batch['bucketName']
        key = self.storage_key(batch, item)
        if not overwrite and object_size(storage.client, bucket, key) == item.size:
            log.info(f'"{item.name}" is already in storage')
            self.track('Already uploaded', item.name, 0)
            item.succeeded = item.skipped = True
            return True
        temporary = not item.path
        try:
            if temporary:
                item.path = os.path.join(self.download_dir, item.upload_name)
                self.download(*self.source_location(item), item.path)
                problems = self.content_problems(item, use_cache=False)
                if problems:
                    for problem in problems:
                        self.fail(item, f'"{item.name}" {problem}')
                    return False
            log.info(f'Uploading "{item.name}" ({readable_size(item.size)})')
            storage.upload(item.path, bucket, key, item.size, re.split(r'[/\\]', item.name)[-1],
                           self.track('Uploading', item.name, item.size), item.md5)
            item.succeeded = True
            return True
        finally:
            if temporary:
                remove_file(item.path)
                item.path = ''

    # ----------------------------------------------------------- final manifest

    def submit_manifest(self, storage, batch):
        """Add file IDs to the manifest and related metadata files, and upload them.

        Problems here are noted, because the data files themselves are uploaded.
        """
        try:
            paths = [self.write_final_manifest(batch)] + self.write_child_files()
            items = [FileItem(os.path.basename(p), p, os.path.getsize(p)) for p in paths]
            manifest_batch = self.hub.create_batch(METADATA, [i.upload_name for i in items])
            try:
                for item in items:
                    try:
                        self.upload_item(storage, manifest_batch, item, overwrite=True)
                    except Exception as e:
                        self.check_cancelled()
                        item.errors = [explain(e)[1]]
                        log.exception(f'Uploading {item.name} failed')
                        self.notes.append(f'{item.name} could not be uploaded: {item.errors[0]}')
            finally:
                self.hub.update_batch(manifest_batch['_id'], [
                    (i.upload_name, i.succeeded, i.errors, i.skipped) for i in items])
        except UploadCancelled:
            raise
        except Exception as e:
            reason = explain(e)[1]
            log.exception(f'The final manifest could not be submitted: {reason}')
            self.notes.append(f'The final manifest could not be submitted: {reason}')

    def write_final_manifest(self, batch):
        if not self.has_ids:
            created = batch.get('files') or []
            ids = {f.get('fileName'): f.get('fileID') for f in created}
            if len(created) == len(self.files) and not all(f.upload_name in ids for f in self.files):
                ids = {f.upload_name: c.get('fileID') for f, c in zip(self.files, created)}
            for item in self.files:
                item.file_id = ids.get(item.upload_name) or ''
            if not all(f.file_id for f in self.files):
                raise UploaderError('Data Hub did not return an ID for every file.')
        by_name = {f.name: f for f in self.files}
        for row in self.rows:
            item = by_name[row[self.name_field]]
            row[self.name_field] = re.split(r'[/\\]', item.name)[-1]
            row[INTERNAL_NAME] = item.upload_name
            row[self.id_field] = item.file_id.removeprefix(ID_PREFIX) if self.omit_prefix else item.file_id
        columns = list(dict.fromkeys(self.columns + [INTERNAL_NAME, self.id_field]))
        path = os.path.splitext(self.manifest_path)[0] + '-final.tsv'
        write_tsv(path, columns, self.rows)
        log.info(f'Wrote the final manifest: {path}')
        return path

    def write_child_files(self):
        """Other metadata files next to the manifest can refer to data files by name, in a
        column such as "file.file_id". Write copies that have the file IDs instead."""
        node_type = self.rows[0].get('type')
        if not node_type:
            return []
        folder = os.path.dirname(self.manifest_path)
        if self.settings.manifest.startswith(S3_SCHEME):
            self.download_child_files(folder)
        column = f'{node_type}.{self.id_field}'
        ids = {row[INTERNAL_NAME]: row[self.id_field] for row in self.rows}
        written = []
        for name in sorted(os.listdir(folder or '.')):
            path = os.path.join(folder, name)
            if not name.endswith(('.tsv', '.txt')) or '-final.' in name or not os.path.isfile(path) \
                    or name == os.path.basename(self.manifest_path):
                continue
            try:
                columns, rows = read_tsv(path)
            except UploaderError as e:
                log.warning(f'Skipped: {e}')
                continue
            if column not in columns:
                continue
            problems, found = [], False
            for number, row in enumerate(rows, start=1):
                value = row[column]
                if not value:
                    continue
                if flat_name(value) in ids:
                    row[column] = ids[flat_name(value)]
                elif not is_file_id(value, self.omit_prefix):
                    problems.append(f'{name}, row {number}: "{value}" is not a file in the manifest '
                                    f'or a valid {self.id_field}')
                    continue
                found = True
            if problems:
                for problem in problems:
                    log.error(problem)
                self.notes.append(f'{name} was not submitted, because {len(problems)} row(s) refer to unknown files.')
            elif found:
                write_tsv(final_name(path), columns, rows)
                written.append(final_name(path))
        return written

    def download_child_files(self, folder):
        bucket, key = split_s3_url(self.settings.manifest)
        prefix = key[:-len(os.path.basename(key))]
        pages = self.open_source().get_paginator('list_objects_v2').paginate(
            Bucket=bucket, Prefix=prefix, Delimiter='/')
        for page in pages:
            for entry in page.get('Contents', []):
                name = os.path.basename(entry['Key'])
                if name.endswith(('.tsv', '.txt')) and entry['Key'] != key:
                    self.download(bucket, entry['Key'], os.path.join(folder, name))
