"""The graphical interface: every button, label, panel and progress bar, and what they do."""
import os
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractItemView, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)

from .constants import CANCELLED, FAILED, PARTIAL, SUCCESS
from .settings import load_settings
from .transfer_timer import readable_time
from .upload_thread import UploadThread

HEADINGS = {SUCCESS: 'Finished', PARTIAL: 'Finished with problems', FAILED: 'Failed', CANCELLED: 'Stopped'}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config_path = None
        self.settings = None
        self.worker = None
        self.stopping = False
        self.close_when_done = False

        buttoncolor = '#B3CBD5'

        boldfont = QFont()
        boldfont.setBold(True)

        self.step1label = QLabel("Step 1: Select a configuration file downloaded from the Submission Portal")
        self.step1label.setFont(boldfont)

        self.setWindowTitle('CRDC Submission Portal Data File Uploader')
        self.resize(760, 720)

        
        
        self.choose_button = QPushButton('Choose configuration file…')
        self.choose_button.setStyleSheet("background-color: #B3CBD5")
        self.choose_button.clicked.connect(self.choose_config)
        self.path_label = self.plain_label('No file chosen')
        top = QHBoxLayout()
        top.addWidget(self.choose_button)
        top.addWidget(self.path_label, 1)

        self.step2label = QLabel("Step 2: Review the configuration and recreate the file if there are errors")
        self.step2label.setFont(boldfont)

        self.table = QTableWidget(0, 2)
        self.table.setAccessibleName('Configuration settings')
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.hide()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        config_box = QGroupBox('Configuration')
        QVBoxLayout(config_box).addWidget(self.table)

        self.step3label = QLabel("Step 3: If configuration is correct click 'Start upload' to start file transfer")
        self.step3label.setFont(boldfont)

        self.start_button = QPushButton('Start upload')
        self.start_button.setStyleSheet("background-color: #B3CBD5")
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_upload)
        self.stop_button = QPushButton('Stop upload')
        self.stop_button.setStyleSheet("background-color: #B3CBD5")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_upload)
        actions = QHBoxLayout()
        actions.addWidget(self.start_button, 1)
        actions.addWidget(self.stop_button, 1)

        self.file_label = self.plain_label()
        self.file_bar = QProgressBar()
        self.file_bar.setAccessibleName('Current file progress')
        self.file_bar.setRange(0, 1000)
        self.time_label = self.plain_label()
        # Updates the times every second, also while no progress is reported
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.show_time)
        self.count_label = self.plain_label()
        self.count_bar = QProgressBar()
        self.count_bar.setAccessibleName('Files uploaded')
        progress_box = QGroupBox('Progress')
        progress = QVBoxLayout(progress_box)
        for widget in (self.file_label, self.file_bar, self.time_label, self.count_label, self.count_bar):
            progress.addWidget(widget)

        self.status_label = self.plain_label('Choose a configuration file to begin.')
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.errorlabel = QLabel("If there are errors, log files in the tmp directory may have information")
        self.errorlabel.setFont(boldfont)

        self.log_view = QPlainTextEdit()
        self.log_view.setAccessibleName('Messages')
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        log_box = QGroupBox('Messages')
        QVBoxLayout(log_box).addWidget(self.log_view)

        self.exit_button = QPushButton('Exit')
        self.exit_button.setStyleSheet("background-color: #B3CBD5")
        # close() leads to closeEvent, which asks first if an upload is running
        self.exit_button.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.exit_button)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self.step1label)
        layout.addLayout(top)
        layout.addWidget(self.step2label)
        layout.addWidget(config_box, 3)
        layout.addWidget(self.step3label)
        layout.addLayout(actions)
        layout.addWidget(progress_box)
        layout.addWidget(self.status_label)
        layout.addWidget(log_box, 2)
        layout.addWidget(self.errorlabel)
        layout.addLayout(bottom)
        self.setCentralWidget(body)
        self.reset_progress()

    @staticmethod
    def plain_label(text=''):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    # ------------------------------------------------------------ configuration

    def choose_config(self):
        folder = os.path.dirname(self.config_path) if self.config_path else os.getcwd()
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose configuration file', folder, 'YAML files (*.yml *.yaml);;All files (*)')
        if path:
            self.config_path = path
            self.path_label.setText(path)
            self.reset_progress()
            if self.load_config():
                self.status_label.setText('Ready to upload.')

    def load_config(self):
        """Read the chosen file and display it. Returns True if it can be used."""
        self.settings, rows, problems = load_settings(self.config_path)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for column, text in enumerate(row):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(i, column, item)
        self.start_button.setEnabled(not problems)
        if problems:
            self.status_label.setText('This configuration cannot be used.\n' + '\n'.join(problems))
        return not problems

    # ------------------------------------------------------------------- upload

    def start_upload(self):
        # Read the file again in case it was edited after it was chosen
        if self.worker or not self.load_config():
            return
        self.reset_progress()
        self.log_view.clear()
        self.choose_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status_label.setText('Connecting to Data Hub…')

        self.worker = UploadThread(self.settings, self)
        self.worker.file_progress.connect(self.show_file_progress)
        self.worker.count_progress.connect(self.show_count)
        self.worker.logged.connect(self.show_log)
        self.worker.completed.connect(self.show_result)
        self.worker.finished.connect(self.upload_finished)
        self.started = time.monotonic()
        self.clock.start()
        self.worker.start()

    def reset_progress(self):
        self.file_label.setText('Current file')
        self.file_bar.setValue(0)
        self.time_label.setText('Elapsed: 0:00')
        self.count_label.setText('Files uploaded')
        self.count_bar.setRange(0, 1)
        self.count_bar.setValue(0)

    def show_file_progress(self, action, name, permille):
        self.file_label.setText(f'{action}: {name}')
        self.file_bar.setValue(permille)
        if not self.stopping:
            self.status_label.setText('Checking files against the manifest…' if action == 'Checking'
                                      else 'Upload in progress…')

    def show_time(self):
        """Elapsed and remaining time of the file in the progress bar."""
        timer = self.worker and self.worker.job.timer
        if timer:
            self.time_label.setText(timer.text())

    def show_count(self, uploaded, failed, total):
        text = f'Files uploaded: {uploaded} of {total}'
        self.count_label.setText(f'{text} ({failed} failed)' if failed else text)
        self.count_bar.setRange(0, max(total, 1))  # a range of 0 to 0 would show a busy animation
        self.count_bar.setValue(uploaded)

    def show_log(self, level, message):
        self.log_view.appendPlainText(message if level == 'INFO' else f'{level}: {message}')

    def show_result(self, result):
        text = f'{HEADINGS[result.status]}: {result.message}'
        if result.report:
            text += f'\nReport: {result.report}'
        self.status_label.setText(text)

    def upload_finished(self):
        self.clock.stop()
        self.time_label.setText(f'Total time: {readable_time(time.monotonic() - self.started)}')
        self.worker.deleteLater()
        self.worker = None
        self.choose_button.setEnabled(True)
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.stopping = False
        if self.close_when_done:
            self.close()

    # ------------------------------------------------------------------- stopping

    def ask_to_stop(self):
        """Returns 'keep' or 'discard', for what to do with unfinished files, or None to go on."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle('Stop upload')
        box.setText('Stop the upload?')
        discard = None
        if self.worker.job.has_started_uploading:
            box.setInformativeText(
                'Finished files stay uploaded either way.\n\n'
                'Keep progress: large files continue from where they stopped the next time you upload them.\n\n'
                'Discard: the unfinished parts of large files are deleted from storage.')
            keep = box.addButton('Stop and keep progress', QMessageBox.ButtonRole.AcceptRole)
            discard = box.addButton('Stop and discard', QMessageBox.ButtonRole.DestructiveRole)
        else:
            box.setInformativeText('No files have been uploaded yet.')
            keep = box.addButton('Stop', QMessageBox.ButtonRole.AcceptRole)
        go_on = box.addButton('Continue uploading', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go_on)
        box.setEscapeButton(go_on)
        box.exec()
        clicked = box.clickedButton()
        if clicked == keep:
            return 'keep'
        return 'discard' if discard is not None and clicked == discard else None

    def stop_upload(self):
        """Ask, and then stop the upload. Returns False if it should go on."""
        choice = self.ask_to_stop()
        if not choice:
            return False
        if self.worker:  # it can have finished while the question was open
            self.stopping = True
            self.stop_button.setEnabled(False)
            self.status_label.setText('Stopping the upload…')
            self.worker.job.cancel(discard=choice == 'discard')
        return True

    def closeEvent(self, event):
        if not self.worker:
            event.accept()
            return
        if not self.close_when_done:
            self.close_when_done = self.stopping or self.stop_upload()
        if self.worker or not self.close_when_done:
            event.ignore()  # if the answer was to stop, upload_finished closes the window
        else:
            event.accept()  # the upload finished while the question was open
