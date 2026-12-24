"""Uploads files to Data Hub's S3 bucket."""
from datetime import datetime, timedelta, timezone

import boto3
import botocore.session
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotoConfig
from botocore.credentials import RefreshableCredentials
from s3transfer.utils import signal_not_transferring, signal_transferring

from .constants import PARALLEL_PARTS, PART_SIZE, log
from .errors import UploaderError
from .multipart_upload import MultipartUpload
from .s3_tools import content_disposition, object_size

# boto3 only gets files that are smaller than this, and sends them in one piece
IN_ONE_PIECE = TransferConfig(multipart_threshold=PART_SIZE)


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
            's3', config=BotoConfig(retries={'max_attempts': 5, 'mode': 'standard'},
                                    max_pool_connections=max(10, PARALLEL_PARTS)))
        # Count progress only while a part is being sent. boto3 does the same itself, but
        # not for the separate calls that MultipartUpload makes.
        events = self.client.meta.events
        events.register_first('request-created.s3', signal_not_transferring, unique_id='s3upload-not-transferring')
        events.register_last('request-created.s3', signal_transferring, unique_id='s3upload-transferring')

    def _fetch(self):
        c = self.hub.credentials()
        in_an_hour = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        return {'access_key': c['accessKeyId'], 'secret_key': c['secretAccessKey'],
                'token': c['sessionToken'], 'expiry_time': c.get('expiration') or in_an_hour}

    def upload(self, path, bucket, key, size, download_name, on_bytes, md5=''):
        """Upload a file. A large one continues where an earlier upload stopped, if it has
        the same MD5."""
        extra_args = {'ACL': 'bucket-owner-full-control',
                      'ContentDisposition': content_disposition(download_name)}
        if size >= PART_SIZE:
            MultipartUpload(self.client, bucket, key, path, size, md5, extra_args, on_bytes).run()
        else:
            self.client.upload_file(path, bucket, key, Config=IN_ONE_PIECE, Callback=on_bytes,
                                    ExtraArgs=extra_args)
        # S3 has confirmed the upload by now. This is an extra check, so not being
        # allowed to read the file back does not count as a failure.
        stored = object_size(self.client, bucket, key)
        if stored is None:
            log.warning(f'{key} was uploaded, but its size could not be checked afterwards.')
        elif stored != size:
            raise UploaderError(f'the uploaded file has {stored} bytes instead of {size}')
