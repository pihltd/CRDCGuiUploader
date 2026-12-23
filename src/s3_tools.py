"""Functions for working with Amazon S3."""
from urllib.parse import quote

from botocore.exceptions import ClientError

from .constants import S3_SCHEME, log
from .errors import UploaderError

EXPIRED_CODES = {'ExpiredToken', 'ExpiredTokenException', 'InvalidToken', 'TokenRefreshRequired'}
HINTS = {
    'AccessDenied': 'The credentials are not allowed to use this location.',
    'RequestTimeTooSkewed': "This computer's clock is wrong. Correct it and try again.",
    'NoSuchBucket': 'The storage bucket does not exist.',
}


def explain(error):
    """Return (S3 error code or None, description).

    boto3 wraps the answer from S3 in other exceptions, so look through the chain.
    """
    e = error
    while e is not None:
        if isinstance(e, UploaderError):
            return None, str(e)
        if isinstance(e, ClientError):
            details = e.response.get('Error', {})
            code = str(details.get('Code', 'Unknown'))
            operation = getattr(e, 'operation_name', None) or 'request'
            text = f"S3 refused {operation}: {code} ({details.get('Message', 'no details given')})"
            return code, f'{text}. {HINTS[code]}' if code in HINTS else text
        e = e.__cause__ or e.__context__
    return None, f'{type(error).__name__}: {error}'


def split_s3_url(url):
    bucket, _, key = url[len(S3_SCHEME):].partition('/')
    return bucket, key


def object_size(client, bucket, key):
    """Size of an S3 object, or None if it is missing or can't be read."""
    try:
        return client.head_object(Bucket=bucket, Key=key)['ContentLength']
    except ClientError as e:
        log.debug(f'Checking {key}: {e}')
        return None


def content_disposition(name):
    """HTTP headers are limited to ASCII, so other characters need a second, encoded name."""
    plain = name.encode('ascii', 'replace').decode().replace('\\', '_').replace('"', '_')
    header = f'attachment; filename="{plain}"'
    return header if plain == name else f"{header}; filename*=UTF-8''{quote(name, safe='')}"
