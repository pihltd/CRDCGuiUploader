"""Runs an upload without freezing the window."""
from PyQt6.QtCore import QThread, pyqtSignal

from .constants import log
from .signal_handler import SignalHandler
from .upload_job import UploadJob


class UploadThread(QThread):
    """Runs the upload in the background so the window stays responsive."""
    file_progress = pyqtSignal(str, str, int)  # action, file name, 0 to 1000
    count_progress = pyqtSignal(int, int, int)  # uploaded, failed, total
    logged = pyqtSignal(str, str)  # level, message
    completed = pyqtSignal(object)  # Result

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.job = UploadJob(settings, self.file_progress.emit, self.count_progress.emit)

    def run(self):
        handler = SignalHandler(self.logged)
        log.addHandler(handler)
        try:
            result = self.job.run()
        finally:
            log.removeHandler(handler)
        self.completed.emit(result)
