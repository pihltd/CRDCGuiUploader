#!/usr/bin/env python3
"""Graphical uploader for the CRDC Data Hub.

    pip install -r requirements.txt
    python main.py

It reads the same YAML configuration files, manifests and archive manifests as the
command line uploader (https://github.com/CBIIT/crdc-datahub-cli-uploader), but does
not use any of its code. Logs, reports and the checksum cache go in ./tmp.
"""
import logging
import os
import sys

from PyQt6.QtWidgets import QApplication

from src.constants import WORK_DIR, log
from src.helpers import time_stamp
from src.main_window import MainWindow

#from crdc_uploader.constants import WORK_DIR, log
#from crdc_uploader.helpers import time_stamp
#from crdc_uploader.main_window import MainWindow


def main():
    # The current folder has to be writable. It may not be when the program is started
    # by double-clicking.
    if not os.access(os.getcwd(), os.W_OK):
        folder = os.path.join(os.path.expanduser('~'), 'CRDC Uploader')
        os.makedirs(folder, exist_ok=True)
        os.chdir(folder)
    os.makedirs(WORK_DIR, exist_ok=True)
    log.setLevel(logging.DEBUG)
    log.propagate = False
    log_file = logging.FileHandler(os.path.join(WORK_DIR, f'uploader-gui-{time_stamp()}.log'), encoding='utf-8')
    log_file.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(log_file)

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
