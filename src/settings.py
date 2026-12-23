"""Reads and checks the YAML configuration file."""
import os
from dataclasses import dataclass

import yaml

from .constants import DATA_FILE, METADATA, S3_SCHEME


@dataclass
class Settings:
    api_url: str = ''
    token: str = ''
    submission: str = ''
    type: str = ''
    data: str = ''
    manifest: str = ''
    archive_manifest: str = ''
    retries: int = 3
    overwrite: bool = False
    dryrun: bool = False
    bypass_archive_validation: bool = False

    @property
    def data_in_s3(self):
        return self.data.startswith(S3_SCHEME)


def load_settings(path):
    """Read a configuration file.

    Returns (settings, rows, problems). rows is a list of (label, value) pairs to
    display. The file is ready to use when problems is empty.
    """
    try:
        with open(path, encoding='utf-8-sig') as f:
            contents = yaml.safe_load(f)
    except yaml.YAMLError as e:
        return None, [], [f'This file is not valid YAML: {e}']
    except (OSError, UnicodeDecodeError) as e:
        return None, [], [f'This file could not be read: {e}']
    raw = contents.get('Config') if isinstance(contents, dict) else None
    if not isinstance(raw, dict) or not raw:
        return None, [], ['This file has no "Config:" section with settings under it.']

    # "api-url" and "api_url" are treated as the same setting
    raw = {str(k).strip().replace('-', '_'): v for k, v in raw.items()}
    problems = []
    settings = Settings()
    for key in ('api_url', 'token', 'submission', 'type', 'data', 'manifest', 'archive_manifest'):
        value = raw.get(key)
        setattr(settings, key, '' if value is None else str(value).strip())
    for key in ('overwrite', 'dryrun', 'bypass_archive_validation'):
        value = raw.get(key)
        text = '' if value is None else str(value).strip().lower()
        if text not in ('', 'true', 'false'):
            problems.append(f'"{key}" must be true or false, not "{value}".')
        setattr(settings, key, text == 'true')
    retries = raw.get('retries')
    if retries not in (None, ''):
        if str(retries).strip().isdigit():
            settings.retries = int(retries) or 3
        else:
            problems.append(f'"retries" must be a whole number, not "{retries}".')

    problems += check_settings(settings)
    known = set(Settings.__dataclass_fields__)
    extra = [(key, str(value)) for key, value in raw.items() if key not in known]
    return settings, settings_rows(settings) + extra, problems


def check_settings(s):
    problems = [f'"{name}" is missing.' for name, value in (
        ('api-url', s.api_url), ('token', s.token), ('submission', s.submission),
        ('type', s.type), ('data', s.data)) if not value]
    if s.type and s.type not in (DATA_FILE, METADATA):
        problems.append(f'"type" must be "{DATA_FILE}" or "{METADATA}", not "{s.type}".')
    if s.data and s.data_in_s3 and s.type == METADATA:
        problems.append('Metadata can only be uploaded from a folder on this computer, not from S3.')
    if s.data and not s.data_in_s3 and not os.path.isdir(s.data):
        problems.append(f'The data folder does not exist: {s.data}')
    if s.type == DATA_FILE:
        if not s.manifest:
            problems.append('"manifest" is missing.')
        for label, path in (('manifest', s.manifest), ('archive manifest', s.archive_manifest)):
            if path and not path.startswith(S3_SCHEME) and not os.path.isfile(path):
                problems.append(f'The {label} file does not exist: {path}')
    return problems


def settings_rows(s):
    def yes_no(value):
        return 'Yes' if value else 'No'

    hidden = '••••••••' + (s.token[-4:] if len(s.token) > 12 else '')
    rows = [
        ('API URL', s.api_url or 'Not set'),
        ('API token', hidden if s.token else 'Not set'),
        ('Submission ID', s.submission or 'Not set'),
        ('Upload type', s.type or 'Not set'),
        ('Data folder', s.data or 'Not set'),
    ]
    if s.type != METADATA:
        rows += [('Manifest', s.manifest or 'Not set'),
                 ('Archive manifest', s.archive_manifest or 'Not set')]
    rows += [('Retries', str(s.retries)),
             ('Overwrite existing files', yes_no(s.overwrite)),
             ('Dry run (validate only)', yes_no(s.dryrun))]
    if s.bypass_archive_validation:
        rows.append(('Skip checking inside zip files', 'Yes'))
    return rows
