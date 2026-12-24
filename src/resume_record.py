"""Remembers which parts of a large file are already in S3."""
import hashlib
import json
import os
import threading

from .constants import WORK_DIR, log


class ResumeRecord:
    """The finished parts of one upload, kept in a file so that a later run can continue it.

    The first line describes the upload. Every finished part adds a line, so little is
    lost if the program or the computer stops suddenly.
    """

    def __init__(self, bucket, key, size, md5):
        self.identity = {'bucket': bucket, 'key': key, 'size': size, 'md5': md5}
        name = hashlib.sha256(f'{bucket}/{key}'.encode()).hexdigest()[:32]
        # Without an MD5 there is no way to tell that the file is still the same
        self.path = os.path.join(WORK_DIR, 'resume', f'{name}.jsonl') if md5 else None
        self.lock = threading.Lock()
        self._clear()

    def _clear(self, upload_id=None, part_size=0):
        self.upload_id, self.part_size = upload_id, part_size
        self.parts = {}  # part number: {'ETag': ..., 'ChecksumCRC32': ...}

    def load(self):
        """Read an earlier record. Returns False if there is none for exactly this file."""
        self._clear()
        if not self.path:
            return False
        try:
            with open(self.path, encoding='utf-8') as f:
                lines = f.read().split('\n')
            header = json.loads(lines[0])
            if any(header[k] != v for k, v in self.identity.items()) or not header['upload_id']:
                return False
            self._clear(header['upload_id'], int(header['part_size']))
        except FileNotFoundError:
            return False
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning(f'Could not read the record of an earlier upload: {e}')
            return False
        for line in lines[1:]:
            try:
                part = json.loads(line)
                self.parts[part['number']] = part['result']
            except (ValueError, KeyError, TypeError):
                break  # the end of the file, or a line that was only partly written
        self._write_all()
        return True

    def start(self, upload_id, part_size):
        self._clear(upload_id, part_size)
        self._write_all()

    def add(self, number, result):
        with self.lock:  # parts finish in several threads
            self.parts[number] = result
            self._write('a', [{'number': number, 'result': result}])

    def delete(self):
        if self.path:
            try:
                os.remove(self.path)
            except OSError:
                pass

    def _write_all(self):
        header = {**self.identity, 'upload_id': self.upload_id, 'part_size': self.part_size}
        self._write('w', [header] + [{'number': n, 'result': r} for n, r in self.parts.items()])

    def _write(self, mode, lines):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, mode, encoding='utf-8') as f:
                f.writelines(json.dumps(line) + '\n' for line in lines)
        except OSError as e:
            log.warning(f'This upload cannot be resumed later, because its record could not be saved: {e}')
            self.path = None
