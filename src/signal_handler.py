"""Connects the log to the window."""
import logging


class SignalHandler(logging.Handler):
    """Sends log messages to the window. Tracebacks only go to the log file."""

    def __init__(self, signal):
        super().__init__(logging.INFO)
        self.signal = signal

    def emit(self, record):
        self.signal.emit(record.levelname, record.getMessage())
