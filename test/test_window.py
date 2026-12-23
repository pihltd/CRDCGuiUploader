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


@pytest.fixture
def answer(monkeypatch):
    """Answers the "Upload in progress" question. Returns a list of the times it was asked."""
    def set_answer(name):
        asked = []
        box = main_window.QMessageBox
        reply = getattr(box.StandardButton, name)
        monkeypatch.setattr(box, 'question', lambda *args: (asked.append(1), reply)[1])
        return asked
    return set_answer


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


def test_exit_button_closes_the_window(window):
    window.exit_button.click()
    assert not window.isVisible()


def test_exit_during_an_upload_can_be_refused(uploading, answer):
    asked = answer('No')
    uploading.exit_button.click()
    assert asked == [1] and uploading.isVisible()
    uploading.worker.job.check_cancelled()  # raises an error if the upload was stopped


def test_exit_during_an_upload(uploading, answer):
    asked = answer('Yes')
    job = uploading.worker.job
    uploading.exit_button.click()
    assert job._cancel.is_set() and uploading.isVisible()  # waits for the upload to stop
    uploading.exit_button.click()
    assert asked == [1]  # does not ask twice
    uploading.upload_finished()
    assert not uploading.isVisible()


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
