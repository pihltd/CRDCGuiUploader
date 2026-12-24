"""The window, the background thread and the log handler. Runs without a screen."""
import logging

import pytest

pytest.importorskip('PyQt6')
from PyQt6.QtWidgets import QApplication

from src import main_window
from src.constants import log
from src.main_window import MainWindow
from src.result import Result
from src.settings import Settings
from src.transfer_timer import TransferTimer
from src.upload_thread import UploadThread


@pytest.fixture(scope='session')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch):
    # Uploads are started but do nothing, so that the tests can play their part
    monkeypatch.setattr(UploadThread, 'start', lambda self: None)
    window = MainWindow()
    window.show()
    yield window
    window.worker = None
    window.close()


@pytest.fixture
def choose(window, monkeypatch):
    def choose(path):
        monkeypatch.setattr(main_window.QFileDialog, 'getOpenFileName', lambda *args: (path, ''))
        window.choose_button.click()
    return choose


@pytest.fixture
def uploading(window, choose, project):
    project.add('a.bin')
    choose(project.save())
    window.start_button.click()
    return window


class FakeMessageBox:
    """Answers a question by clicking the button with the given text."""
    Icon, ButtonRole = main_window.QMessageBox.Icon, main_window.QMessageBox.ButtonRole
    click = None  # text of the button
    while_open = None  # something that happens before the click
    shown = []  # texts of the buttons, for every question

    def __init__(self, _parent):
        self.buttons = []

    def addButton(self, text, _role):
        self.buttons.append(text)
        return text

    def setDefaultButton(self, button):
        assert button == 'Continue uploading'

    setEscapeButton = setDefaultButton

    def setIcon(self, _icon):
        pass

    setWindowTitle = setText = setInformativeText = setIcon

    def exec(self):
        self.shown.append(self.buttons)
        if self.while_open:
            type(self).while_open()

    def clickedButton(self):
        assert self.click in self.buttons
        return self.click


@pytest.fixture
def question(monkeypatch):
    monkeypatch.setattr(main_window, 'QMessageBox', FakeMessageBox)
    monkeypatch.setattr(FakeMessageBox, 'shown', [])
    monkeypatch.setattr(FakeMessageBox, 'while_open', None)
    return FakeMessageBox


@pytest.fixture
def cancelled(uploading, monkeypatch):
    """The values of discard with which the upload was stopped."""
    calls = []
    uploading.worker.job.storage = object()  # as if files are being uploaded
    monkeypatch.setattr(uploading.worker.job, 'cancel', lambda discard=False: calls.append(discard))
    return calls


def test_at_the_start(window):
    assert window.choose_button.isEnabled() and not window.start_button.isEnabled()
    assert window.file_bar.value() == 0 and window.count_bar.value() == 0


def test_choosing_a_configuration(window, choose, project):
    choose(project.save())
    shown = {window.table.item(i, 0).text(): window.table.item(i, 1).text() for i in range(window.table.rowCount())}
    assert shown['Submission ID'] == 'S1' and shown['Manifest'] == str(project.manifest)
    assert 'secret' not in str(shown)
    assert window.start_button.isEnabled() and window.status_label.text() == 'Ready to upload.'


def test_choosing_a_bad_configuration(window, choose, project):
    project.config['type'] = 'pictures'
    choose(project.save())
    assert not window.start_button.isEnabled()
    assert '"type" must be' in window.status_label.text()


def test_cancelling_the_file_picker_changes_nothing(window, choose, project):
    choose(project.save())
    choose('')
    assert window.start_button.isEnabled() and window.table.rowCount() > 0


def test_start(uploading):
    assert uploading.worker is not None
    assert not uploading.start_button.isEnabled() and not uploading.choose_button.isEnabled()


def test_start_reads_the_file_again(window, choose, project):
    choose(project.save())
    del project.config['token']
    project.save()
    window.start_button.click()
    assert window.worker is None and '"token" is missing' in window.status_label.text()


def test_progress_and_result(uploading):
    worker = uploading.worker
    worker.file_progress.emit('Uploading', 'a.bin', 400)
    worker.count_progress.emit(1, 0, 3)
    assert uploading.file_label.text() == 'Uploading: a.bin' and uploading.file_bar.value() == 400
    assert uploading.count_bar.value() == 1 and uploading.count_bar.maximum() == 3
    worker.count_progress.emit(2, 1, 3)
    assert uploading.count_label.text() == 'Files uploaded: 2 of 3 (1 failed)'
    worker.logged.emit('INFO', 'hello')
    worker.logged.emit('ERROR', 'oh no')
    assert uploading.log_view.toPlainText() == 'hello\nERROR: oh no'
    worker.completed.emit(Result('partial', '2 of 3 file(s) uploaded.', '/tmp/report.tsv'))
    assert uploading.status_label.text() == \
        'Finished with problems: 2 of 3 file(s) uploaded.\nReport: /tmp/report.tsv'
    uploading.upload_finished()
    assert uploading.worker is None
    assert uploading.start_button.isEnabled() and uploading.choose_button.isEnabled()
    assert not uploading.stop_button.isEnabled()


def test_times_are_shown(uploading):
    now = [100.0]
    uploading.show_time()
    assert uploading.time_label.text() == 'Elapsed: 0:00'  # before the first file
    timer = uploading.worker.job.timer = TransferTimer(1000, lambda: now[0])
    now[0] += 10
    timer.add(100)
    uploading.show_time()
    assert uploading.time_label.text() == 'Elapsed: 0:10    Remaining: about 1:30'
    now[0] += 1
    uploading.show_time()  # keeps counting without any news from the upload
    assert uploading.time_label.text().startswith('Elapsed: 0:11')


def test_clock_runs_only_during_an_upload(uploading):
    assert uploading.clock.isActive()
    uploading.started -= 3725
    uploading.upload_finished()
    assert not uploading.clock.isActive()
    assert uploading.time_label.text() == 'Total time: 1:02:05'
    uploading.show_time()  # harmless if one is still on its way


def test_exit_button_closes_the_window(window):
    window.exit_button.click()
    assert not window.isVisible()


@pytest.mark.parametrize('button, discard', [('Stop and keep progress', False), ('Stop and discard', True)])
def test_stop_button(uploading, question, cancelled, button, discard):
    question.click = button
    uploading.stop_button.click()
    assert cancelled == [discard]
    assert not uploading.stop_button.isEnabled() and uploading.status_label.text() == 'Stopping the upload…'
    uploading.worker.file_progress.emit('Uploading', 'a.bin', 500)
    assert uploading.status_label.text() == 'Stopping the upload…'
    uploading.worker.completed.emit(Result('cancelled', '0 of 1 file(s) uploaded.'))
    uploading.upload_finished()
    assert uploading.isVisible() and uploading.start_button.isEnabled()  # ready for another upload
    assert uploading.status_label.text() == 'Stopped: 0 of 1 file(s) uploaded.'


def test_stop_button_works_again_for_the_next_upload(uploading, question, cancelled):
    question.click = 'Stop and keep progress'
    uploading.stop_button.click()
    uploading.upload_finished()
    assert not uploading.stop_button.isEnabled()
    uploading.start_button.click()
    assert uploading.stop_button.isEnabled() and not uploading.stopping


def test_stop_can_be_refused(uploading, question, cancelled):
    question.click = 'Continue uploading'
    uploading.stop_button.click()
    assert cancelled == [] and uploading.stop_button.isEnabled()


def test_nothing_to_discard_before_uploading(uploading, question, cancelled):
    uploading.worker.job.storage = None
    question.click = 'Stop'
    uploading.stop_button.click()
    assert question.shown == [['Stop', 'Continue uploading']] and cancelled == [False]


def test_upload_finishes_while_asking_to_stop(uploading, question, cancelled):
    question.click = 'Stop and discard'
    question.while_open = uploading.upload_finished
    uploading.stop_button.click()
    assert cancelled == [] and uploading.isVisible() and uploading.start_button.isEnabled()


def test_stop_button_is_off_without_an_upload(window):
    assert not window.stop_button.isEnabled()


def test_exit_during_an_upload_can_be_refused(uploading, question, cancelled):
    question.click = 'Continue uploading'
    uploading.exit_button.click()
    assert cancelled == [] and uploading.isVisible()
    uploading.upload_finished()
    assert uploading.isVisible()


def test_exit_during_an_upload(uploading, question, cancelled):
    question.click = 'Stop and discard'
    uploading.exit_button.click()
    assert cancelled == [True] and uploading.isVisible()  # waits for the upload to stop
    uploading.exit_button.click()
    assert len(question.shown) == 1  # does not ask twice
    uploading.upload_finished()
    assert not uploading.isVisible()


def test_exit_after_stop_does_not_ask_again(uploading, question, cancelled):
    question.click = 'Stop and keep progress'
    uploading.stop_button.click()
    uploading.exit_button.click()
    assert len(question.shown) == 1 and uploading.isVisible()
    uploading.upload_finished()
    assert not uploading.isVisible()


@pytest.mark.parametrize('button, closes', [('Stop and discard', True), ('Continue uploading', False)])
def test_upload_finishes_while_asking_to_exit(uploading, question, cancelled, button, closes):
    question.click = button
    question.while_open = uploading.upload_finished
    uploading.exit_button.click()
    assert cancelled == [] and uploading.isVisible() is not closes


def test_thread_reports_log_messages_and_the_result(app, monkeypatch):
    log.setLevel(logging.DEBUG)
    thread = UploadThread(Settings())
    messages, results = [], []
    thread.logged.connect(lambda *message: messages.append(message))
    thread.completed.connect(results.append)

    def upload():
        log.debug('details')
        log.info('shown')
        return Result('success', 'done')
    monkeypatch.setattr(thread.job, 'run', upload)
    before = list(log.handlers)
    thread.run()  # called directly, so it runs in this thread
    assert messages == [('INFO', 'shown')] and results == [Result('success', 'done')]
    assert log.handlers == before
