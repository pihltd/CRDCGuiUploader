"""Uploads files to Data Hub's S3 bucket."""
from datetime import datetime, timedelta, timezone

import boto3
import botocore.session
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotoConfig
from botocore.credentials import RefreshableCredentials

from .constants import MB, log
from .errors import UploaderError
from .s3_tools import content_disposition, object_size

# boto3 splits larger files into parts of this size, uploads several at once and retries
# failed ones. It uses bigger parts if a file needs more than the 10,000 that S3 allows.
TRANSFER = TransferConfig(multipart_threshold=16 * MB, multipart_chunksize=16 * MB, max_concurrency=5)


class Storage:
    """Data Hub's bucket, opened with temporary credentials.

    New credentials are fetched shortly before the current ones expire, even in the
    middle of a file.
    """

    def __init__(self, hub):
        self.hub = hub
        self.connect()

    def connect(self):
        session = botocore.session.get_session()
        # botocore has no public way to set refreshable credentials on a session
        session._credentials = RefreshableCredentials.create_from_metadata(
            metadata=self._fetch(), refresh_using=self._fetch, method='crdc-datahub')
        self.client = boto3.Session(botocore_session=session).client(
            's3', config=BotoConfig(retries={'max_attempts': 5, 'mode': 'standard'}))

    def _fetch(self):
        c = self.hub.credentials()
        in_an_hour = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        return {'access_key': c['accessKeyId'], 'secret_key': c['secretAccessKey'],
                'token': c['sessionToken'], 'expiry_time': c.get('expiration') or in_an_hour}

    def upload(self, path, bucket, key, size, download_name, on_bytes):
        self.client.upload_file(
            path, bucket, key, Config=TRANSFER, Callback=on_bytes,
            ExtraArgs={'ACL': 'bucket-owner-full-control',
                       'ContentDisposition': content_disposition(download_name)})
        # S3 has confirmed the upload by now. This is an extra check, so not being
        # allowed to read the file back does not count as a failure.
        stored = object_size(self.client, bucket, key)
        if stored is None:
            log.warning(f'{key} was uploaded, but its size could not be checked afterwards.')
        elif stored != size:
            raise UploaderError(f'the uploaded file has {stored} bytes instead of {size}')
