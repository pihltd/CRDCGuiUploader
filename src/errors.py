"""Exceptions used by the uploader."""


class UploaderError(Exception):
    """A problem with a message that can be shown to the user as it is."""


class UploadCancelled(Exception):
    pass
