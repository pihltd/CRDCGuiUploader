"""Small functions that are not about uploading as such."""
import os
import time

from .constants import log


def time_stamp():
    return time.strftime('%Y-%m-%dT%H%M%S')


def readable_size(size):
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if size < 1024:
            return f'{size:.0f} {unit}' if unit == 'bytes' else f'{size:.1f} {unit}'
        size /= 1024
    return f'{size:.1f} TB'


def remove_file(path):
    for wait in (0, 1, 5):  # Windows can keep a file locked for a moment
        time.sleep(wait)
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError as e:
            error = e
    log.warning(f'Could not delete the temporary file {path}: {error}')
