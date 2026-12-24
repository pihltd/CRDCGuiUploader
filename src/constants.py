"""Values and the log that the other files share."""
import logging

# Version of the official uploader that this program behaves like. Data Hub reports
# the version it expects, and a higher major version means uploads must be updated.
UPLOADER_VERSION = '4.3'
VERSION_API = 'https://hub.datacommons.cancer.gov/api/graphql'
DATA_FILE, METADATA = 'data file', 'metadata'
S3_SCHEME = 's3://'
ID_PREFIX = 'dg.4DFC/'
INTERNAL_NAME = 'internal_file_name'
MB = 1024 * 1024
# Files of this size or larger are uploaded in parts, which can be resumed. More parts at
# once can be faster on a fast connection, but can cause timeouts on a slow one.
PART_SIZE = 16 * MB
PARALLEL_PARTS = 5
MAX_CREATE_BATCH_SIZE = 5 * MB
MAX_UPDATE_BATCH_SIZE = 10 * MB
API_TIMEOUT = (30, 600)  # seconds to connect, seconds to wait for an answer
WORK_DIR = 'tmp'
SUCCESS, PARTIAL, FAILED, CANCELLED = 'success', 'partial', 'failed', 'cancelled'
log = logging.getLogger('crdc_uploader')
