"""Data Hub's GraphQL API."""
import json

import requests

from .constants import API_TIMEOUT, MAX_CREATE_BATCH_SIZE, MAX_UPDATE_BATCH_SIZE, VERSION_API
from .errors import UploaderError


class DataHub:
    """Data Hub's GraphQL API. Every method raises UploaderError if it fails."""

    def __init__(self, settings):
        self.url = settings.api_url
        self.submission = settings.submission
        self.headers = {'Authorization': f'Bearer {settings.token}'}

    def _call(self, action, name, query, url=None, headers=None):
        try:
            response = requests.post(url or self.url, headers=self.headers if headers is None else headers,
                                     json={'query': query}, timeout=API_TIMEOUT)
        except requests.RequestException as e:
            raise UploaderError(f'Could not {action}: no answer from Data Hub ({type(e).__name__}: {e})') from e
        try:
            body = response.json()
        except ValueError:
            body = None
        errors = body.get('errors') if isinstance(body, dict) else None
        if errors:
            raise UploaderError(f'Could not {action}: {error_text(errors)}')
        if response.status_code != 200 or not isinstance(body, dict):
            raise UploaderError(f'Could not {action}: Data Hub answered with HTTP status {response.status_code}')
        result = (body.get('data') or {}).get(name)
        if not result:
            raise UploaderError(f'Could not {action}: Data Hub sent an empty answer')
        return result

    def expected_version(self):
        return self._call('check the uploader version', 'retrieveCLIUploaderVersion',
                          'query { retrieveCLIUploaderVersion }', url=self.url or VERSION_API, headers={})

    def file_config(self):
        """Column names and other settings for the submission's data commons."""
        return self._call(
            "get this submission's settings", 'retrieveFileNodeConfig',
            f'query {{ retrieveFileNodeConfig(submissionID: {json.dumps(self.submission)}) '
            '{ id_field name_field size_field md5_field omit_DCF_prefix heartbeat_interval } }')

    def credentials(self):
        return self._call(
            'get temporary upload credentials', 'createTempCredentials',
            f'mutation {{ createTempCredentials(submissionID: {json.dumps(self.submission)}) '
            '{ accessKeyId secretAccessKey sessionToken expiration } }')

    def create_batch(self, upload_type, names):
        query = (f'mutation {{ createBatch(submissionID: {json.dumps(self.submission)}, '
                 f'type: {json.dumps(upload_type)}, files: {json.dumps(names)}) '
                 '{ _id bucketName filePrefix files { fileID fileName } status createdAt } }')
        if len(query) > MAX_CREATE_BATCH_SIZE:
            raise UploaderError(f'{len(names)} files are too many for one upload. '
                                'Split the manifest into smaller ones.')
        batch = self._call('create an upload batch', 'createBatch', query)
        if not all(batch.get(key) for key in ('_id', 'bucketName', 'filePrefix')):
            raise UploaderError('Could not create an upload batch: Data Hub sent an incomplete answer')
        return batch

    def update_batch(self, batch_id, files=(), uploading=False):
        """files is a list of (name, succeeded, errors, skipped)"""
        items = ', '.join(
            f'{{fileName: {json.dumps(name)}, succeeded: {json.dumps(bool(ok))}, '
            f'errors: {json.dumps(list(errors))}, skipped: {json.dumps(bool(skipped))}}}'
            for name, ok, errors, skipped in files)
        query = (f'mutation {{ updateBatch(batchID: {json.dumps(batch_id)}, files: [{items}], '
                 f'uploading: {json.dumps(uploading)}) {{ _id status updatedAt }} }}')
        if len(query) > MAX_UPDATE_BATCH_SIZE:
            raise UploaderError('Could not update the batch: there are too many files or error messages')
        return self._call('update the batch', 'updateBatch', query)


def error_text(errors):
    if not isinstance(errors, list):
        return str(errors)
    return '; '.join(str(e.get('message', e)) if isinstance(e, dict) else str(e) for e in errors)
