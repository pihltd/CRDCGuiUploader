"""Uploads a large file in parts, and continues an earlier upload that was interrupted."""
import threading
from concurrent.futures import ThreadPoolExecutor

from s3transfer.utils import ReadFileChunk

from .constants import MB, PARALLEL_PARTS, PART_SIZE, log
from .helpers import readable_size
from .resume_record import ResumeRecord
from .s3_tools import explain

MAX_PARTS = 10_000  # S3's limit
# S3's answers when an earlier upload can't be continued, for example because it was
# removed from the bucket or belongs to other credentials
CANNOT_RESUME = {'NoSuchUpload', 'InvalidPart', 'InvalidPartOrder', 'AccessDenied'}


def part_size_for(size):
    """Normally PART_SIZE. Larger, in whole MB, if the file would need too many parts."""
    needed = -(-size // MAX_PARTS)
    return max(PART_SIZE, -(-needed // MB) * MB if needed > PART_SIZE else 0)


def discard_upload(client, bucket, key, size, md5):
    """Delete the parts of an unfinished upload from S3. Returns False if there are none."""
    record = ResumeRecord(bucket, key, size, md5)
    if not record.load():
        return False
    try:
        client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=record.upload_id)
    except Exception as e:
        if explain(e)[0] != 'NoSuchUpload':  # that would mean they are already gone
            raise  # the record is kept, so the upload can still be resumed
    record.delete()
    return True


class MultipartUpload:

    def __init__(self, client, bucket, key, path, size, md5, extra_args, on_bytes):
        self.client = client
        self.target = {'Bucket': bucket, 'Key': key}
        self.path, self.size = path, size
        self.extra_args = extra_args
        self.on_bytes = on_bytes
        self.record = ResumeRecord(bucket, key, size, md5)
        self.reported = 0
        self.failed = threading.Event()
        self.lock = threading.Lock()

    def run(self):
        resumed = self.record.load()
        if not resumed:
            self._start()
        try:
            self._finish()
        except Exception as e:
            code, reason = explain(e)
            if not resumed or code not in CANNOT_RESUME:
                raise  # what is done so far is recorded, so the next attempt continues
            log.warning(f'The earlier upload cannot be continued, so it starts again: {reason}')
            self._start()  # replaces the record, but only if S3 accepts the new upload
            self._report(-self.reported, jump=True)
            self._finish()

    def _start(self):
        # The checksum type has to be the same for the upload and all of its parts
        answer = self.client.create_multipart_upload(**self.target, **self.extra_args, ChecksumAlgorithm='CRC32')
        self.record.start(answer['UploadId'], part_size_for(self.size))

    def _finish(self):
        """Upload the parts that are missing, then have S3 put them together."""
        part_size = self.record.part_size
        numbers = range(1, -(-self.size // part_size) + 1)
        done = sum(min(part_size, self.size - (n - 1) * part_size) for n in numbers if n in self.record.parts)
        if done:
            log.info(f'Continuing an earlier upload: {readable_size(done)} of '
                     f'{readable_size(self.size)} is already in storage')
            self._report(done, jump=True)
        self.failed.clear()
        with ThreadPoolExecutor(PARALLEL_PARTS, thread_name_prefix='upload') as pool:
            futures = [pool.submit(self._send, n) for n in numbers if n not in self.record.parts]
        # Leaving the "with" block waited for parts that were on their way, to keep them
        for future in futures:
            future.result()  # raises the error, if there was one
        self.client.complete_multipart_upload(
            **self.target, UploadId=self.record.upload_id,
            MultipartUpload={'Parts': [{'PartNumber': n, **self.record.parts[n]} for n in numbers]})
        self.record.delete()

    def _send(self, number):
        if self.failed.is_set():
            return
        try:
            self._send_part(number)
        except BaseException:
            self.failed.set()  # don't start any more parts
            raise

    def _send_part(self, number):
        # Progress is only counted while sending, not while calculating the checksum.
        # The event handlers in Storage switch it on and off.
        start = (number - 1) * self.record.part_size
        with ReadFileChunk.from_filename(self.path, start, self.record.part_size,
                                         callbacks=[self._report], enable_callbacks=False) as body:
            answer = self.client.upload_part(**self.target, UploadId=self.record.upload_id, PartNumber=number,
                                             Body=body, ChecksumAlgorithm='CRC32')
        self.record.add(number, {k: answer[k] for k in ('ETag', 'ChecksumCRC32') if answer.get(k)})

    def _report(self, bytes_transferred, jump=False):  # s3transfer passes the number by name
        with self.lock:
            self.reported += bytes_transferred
        if jump:  # to another position, without sending anything
            self.on_bytes(bytes_transferred, jump=True)
        else:
            self.on_bytes(bytes_transferred)
