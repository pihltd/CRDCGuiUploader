"""Saves checksums between runs."""
import csv
import os

from .constants import WORK_DIR, log


class Md5Cache:
    """Remembers checksums, so unchanged files aren't read again on the next run."""
    COLUMNS = ['file_path', 'file_size', 'md5sum', 'modifiedAt']

    def __init__(self):
        self.path = os.path.join(WORK_DIR, 'md5', 'md5_cache.csv')
        self.entries = {}
        try:
            with open(self.path, encoding='utf-8', newline='') as f:
                for row in csv.DictReader(f):
                    self.entries[row['file_path'], row['file_size'], row['modifiedAt']] = row['md5sum']
        except (OSError, KeyError, UnicodeDecodeError, csv.Error):
            pass  # there is no cache yet, or it is damaged

    @staticmethod
    def key(path):
        info = os.stat(path)
        return os.path.abspath(path), str(info.st_size), str(info.st_mtime)

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, 'w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(self.COLUMNS)
                writer.writerows([path, size, md5, modified]
                                 for (path, size, modified), md5 in self.entries.items())
        except OSError as e:
            log.warning(f'Could not save the checksum cache: {e}')
