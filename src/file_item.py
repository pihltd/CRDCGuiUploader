"""One file to upload, and the rules for file names and file IDs."""
import os
import re
import uuid
from dataclasses import dataclass, field

from .constants import ID_PREFIX


@dataclass
class FileItem:
    name: str  # as written in the manifest, may include folders
    path: str
    size: int | None = None
    md5: str = ''
    file_id: str = ''
    succeeded: bool = False
    skipped: bool = False
    errors: list = field(default_factory=list)

    @property
    def upload_name(self):
        """Files are stored without folders, so a/b.txt becomes a_b.txt."""
        return flat_name(self.name)


def flat_name(name):
    return name.replace('/', '_').replace('\\', '_')


def is_file_id(value, omit_prefix):
    if not omit_prefix:
        if not value.startswith(ID_PREFIX):
            return False
        value = value[len(ID_PREFIX):]
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return str(parsed) == value and parsed.version in (1, 2, 3, 4, 5)


def name_problems(name):
    problems = []
    if os.path.isabs(name) or name.startswith(('/', '\\')):
        problems.append('must not be an absolute path')
    if re.search(r'[*:|]', name):
        problems.append('must not contain * : or |')
    if len(name) > 255:
        problems.append('is longer than 255 characters')
    return problems
