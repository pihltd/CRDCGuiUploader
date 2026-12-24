"""Whole uploads, run against a fake Data Hub and a fake S3."""
import pathlib
import zipfile

import pytest
from conftest import UUID, md5, read_rows, s3_error

ID = 'dg.4DFC/' + UUID


@pytest.fixture
def three(project):
    for name in ('a.bin', 'folder/b.bin', 'c.bin'):
        project.add(name)
    return project


def errors(outcome):
    return [e for f in outcome.job.files for e in f.errors]


# ------------------------------------------------------------- successful uploads

def test_uploads_everything(three, run, hub, s3):
    outcome = run()
    assert outcome.result.status == 'success'
    assert s3.uploads == ['sub/data file/a.bin', 'sub/data file/folder_b.bin', 'sub/data file/c.bin',
                          'sub/metadata/files-final.tsv']
    assert s3.objects['hub', 'sub/data file/folder_b.bin'] == (three.data / 'folder/b.bin').read_bytes()
    assert hub.batches == [('data file', ['a.bin', 'folder_b.bin', 'c.bin']), ('metadata', ['files-final.tsv'])]
    assert hub.results['batch1'] == {n: (True, [], False) for n in ('a.bin', 'folder_b.bin', 'c.bin')}
    assert hub.results['batch2'] == {'files-final.tsv': (True, [], False)}


def test_progress(three, run):
    outcome = run()
    assert outcome.counts == [(0, 0, 3), (1, 0, 3), (2, 0, 3), (3, 0, 3), (3, 0, 3)]
    for action in ('Checking', 'Uploading'):
        steps = [p for a, name, p in outcome.file_events if (a, name) == (action, 'a.bin')]
        assert steps[0] == 0 and steps[-1] == 1000 and steps == sorted(steps)


def test_report(three, run):
    rows = read_rows(pathlib.Path(run().result.report))
    assert [(r['file_name'], r['succeeded']) for r in rows] == \
        [('a.bin', 'True'), ('folder/b.bin', 'True'), ('c.bin', 'True')]


def test_empty_file(project, run):
    project.add('empty.txt', b'')
    assert run().result.status == 'success'


def test_metadata(project, run, hub):
    project.config['type'] = 'metadata'
    for name in ('b.tsv', 'a.txt', 'ignored.csv'):
        (project.data / name).write_text('x')
    assert run().result.status == 'success'
    assert hub.batches == [('metadata', ['a.txt', 'b.tsv'])]


def test_metadata_folder_without_files(project, run, hub):
    project.config['type'] = 'metadata'
    outcome = run()
    assert outcome.result.status == 'failed' and 'no .tsv or .txt' in outcome.result.message
    assert hub.batches == []


def test_dry_run_uploads_nothing(three, run, hub, s3):
    three.config['dryrun'] = True
    assert run().result.status == 'success'
    assert hub.batches == [] and s3.uploads == []


@pytest.mark.parametrize('overwrite', [False, True])
def test_files_already_in_storage(three, run, hub, s3, overwrite):
    three.config['overwrite'] = overwrite
    run()
    s3.uploads.clear()
    hub.results.clear()
    outcome = run()
    assert outcome.result.status == 'success'
    assert ('sub/data file/a.bin' in s3.uploads) is overwrite
    assert ('3 already in storage' in outcome.result.message) is not overwrite


def test_different_size_in_storage_is_replaced(project, run, s3):
    path = project.add('a.bin')
    s3.objects['hub', 'sub/data file/a.bin'] = b'old'
    run()
    assert s3.objects['hub', 'sub/data file/a.bin'] == path.read_bytes()


def test_checksums_are_reused(three, run):
    assert 'Checking' in {action for action, _name, _part in run().file_events}
    assert 'Checking' not in {action for action, _name, _part in run().file_events}


# ---------------------------------------------------------------------- manifest

def test_final_manifest(three, run):
    three.rows[0]['md5sum'] = three.rows[0]['md5sum'].upper()
    run()
    rows = read_rows(three.manifest.parent / 'files-final.tsv')
    assert [(r['file_name'], r['internal_file_name'], r['file_id']) for r in rows] == [
        ('a.bin', 'a.bin', ID + '0'), ('b.bin', 'folder_b.bin', ID + '1'), ('c.bin', 'c.bin', ID + '2')]
    assert rows[0]['md5sum'].islower() and rows[0]['type'] == 'file'
    assert read_rows(three.manifest)[1]['file_name'] == 'folder/b.bin'  # the original is not changed


def test_final_manifest_is_always_replaced(three, run, s3):
    """Even if one of the same size is in storage, because its content can differ."""
    run()
    key = 'hub', 'sub/metadata/files-final.tsv'
    correct = s3.objects[key]
    s3.objects[key] = b'x' * len(correct)
    run()
    assert s3.objects[key] == correct


def test_ids_without_prefix(three, run, hub):
    hub.config['omit_DCF_prefix'] = True
    run()
    assert read_rows(three.manifest.parent / 'files-final.tsv')[0]['file_id'] == UUID + '0'


def test_ids_from_the_manifest_are_kept(project, run):
    project.columns.append('file_id')
    project.add('a.bin', file_id=ID + 'f')
    assert run().result.status == 'success'
    assert read_rows(project.manifest.parent / 'files-final.tsv')[0]['file_id'] == ID + 'f'


def test_other_column_names(project, run, hub):
    hub.config.update(name_field='name', size_field='size', md5_field='sum', id_field='key')
    project.columns = ['type', 'name', 'size', 'sum']
    project.add('a.bin')
    row = project.rows[0]
    row.update(name=row['file_name'], size=row['file_size'], sum=row['md5sum'])
    assert run().result.status == 'success'
    assert read_rows(project.manifest.parent / 'files-final.tsv')[0]['key'] == ID + '0'


def test_child_files_get_file_ids(three, run, hub):
    folder = three.manifest.parent
    three.write_tsv(folder / 'sample.tsv', ['type', 'file.file_id'], [
        {'type': 'sample', 'file.file_id': 'folder/b.bin'}, {'type': 'sample'},
        {'type': 'sample', 'file.file_id': ID + '9'}])
    three.write_tsv(folder / 'unrelated.tsv', ['type'], [{'type': 'study'}])
    assert run().result.status == 'success'
    assert [r['file.file_id'] for r in read_rows(folder / 'sample-final.tsv')] == [ID + '1', '', ID + '9']
    assert hub.batches[1] == ('metadata', ['files-final.tsv', 'sample-final.tsv'])


def test_child_file_with_unknown_file_is_not_submitted(three, run, hub):
    three.write_tsv(three.manifest.parent / 'sample.tsv', ['type', 'file.file_id'],
                    [{'type': 'sample', 'file.file_id': 'nowhere.bin'}])
    outcome = run()
    assert outcome.result.status == 'partial' and 'sample.tsv was not submitted' in outcome.result.message
    assert hub.batches[1] == ('metadata', ['files-final.tsv'])


def test_final_manifest_cannot_be_uploaded(three, run, hub, s3):
    s3.errors['files-final.tsv'] = [s3_error('AccessDenied')]
    outcome = run()
    assert outcome.result.status == 'partial' and 'files-final.tsv could not be uploaded' in outcome.result.message
    assert hub.results['batch2']['files-final.tsv'][0] is False


# -------------------------------------------------------------------- validation

@pytest.mark.parametrize('change, expected', [
    ({'md5sum': '0' * 32}, 'has MD5'), ({'md5sum': ''}, 'the MD5 of "bad.bin" is missing'),
    ({'file_size': '1'}, 'but the manifest says 1'), ({'file_size': 'big'}, 'not a number'),
    ({'file_name': 'missing.bin'}, 'does not exist'), ({'file_name': ''}, 'file name is empty'),
    ({'file_name': 'a*.bin'}, 'must not contain'), ({'file_name': '/etc/hosts'}, 'absolute path'),
])
def test_invalid_file_stops_everything(project, run, hub, s3, change, expected):
    project.add('good.bin')
    project.add('bad.bin', **change)
    outcome = run()
    assert outcome.result.status == 'failed' and '1 of 2 file(s) failed validation' in outcome.result.message
    assert len(errors(outcome)) == 1 and expected in errors(outcome)[0]
    assert hub.batches == [] and s3.uploads == []


def test_size_can_have_thousands_separators(project, run):
    project.add('a.bin', b'x' * 1234, file_size='1,234')
    assert run().result.status == 'success'


def test_invalid_id(project, run):
    project.columns.append('file_id')
    project.add('a.bin', file_id=UUID + '0')
    assert 'is not a valid file_id' in errors(run())[0]


def test_names_that_would_overwrite_each_other(project, run):
    project.add('a/b.bin')
    project.add('a_b.bin')
    assert 'would both be stored as "a_b.bin"' in errors(run())[0]


def test_same_file_on_two_rows(project, run, hub):
    project.add('a.bin')
    project.rows.append(dict(project.rows[0]))
    assert run().result.status == 'success'
    assert hub.batches[0] == ('data file', ['a.bin'])
    assert len(read_rows(project.manifest.parent / 'files-final.tsv')) == 2


def test_same_name_with_different_md5(project, run):
    project.add('a.bin')
    project.rows.append({**project.rows[0], 'md5sum': '0' * 32})
    assert 'listed more than once' in errors(run())[0]


def test_manifest_without_required_columns(project, run):
    project.columns.remove('md5sum')
    project.add('a.bin')
    assert 'missing these columns: md5sum' in run().result.message


def test_empty_manifest(project, run):
    assert 'does not list any files' in run().result.message


# --------------------------------------------------------------------- zip files

@pytest.fixture
def zipped(project):
    """A zip file and a matching archive manifest. Change zipped.members to break it."""
    path = project.root / 'z.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in ('in/a.txt', 'b.txt', '__MACOSX/a', '.DS_Store'):
            archive.writestr(name, name * 10)
    project.add('z.zip', path.read_bytes())
    project.members = [{'archive_name': 'z.zip', 'file_path': n, 'file_size': str(len(n) * 10),
                        'md5': md5((n * 10).encode())} for n in ('in/a.txt', 'b.txt')]
    project.config['archive_manifest'] = str(project.root / 'archive.tsv')

    def save():
        project.write_tsv(project.root / 'archive.tsv', ['archive_name', 'file_path', 'file_size', 'md5'],
                          project.members)
    project.save_archive = save
    save()
    return project


def test_zip_matches(zipped, run):
    assert run().result.status == 'success'


@pytest.mark.parametrize('change, expected', [
    ({'file_path': 'gone.txt'}, 'does not contain gone.txt'), ({'file_size': '1'}, 'archive manifest says 1'),
    ({'md5': '0' * 32}, 'with MD5'), ({'archive_name': 'other.zip'}, None),
])
def test_zip_does_not_match(zipped, run, change, expected):
    zipped.members[0].update(change)
    zipped.save_archive()
    outcome = run()
    if expected:
        assert outcome.result.status == 'failed' and expected in errors(outcome)[0]
    else:  # a file in the zip that is not listed is only a warning
        assert outcome.result.status == 'success'


def test_zip_needs_an_archive_manifest(zipped, run):
    del zipped.config['archive_manifest']
    assert 'does not list its contents' in errors(run())[0]
    zipped.config['bypass_archive_validation'] = True
    assert run().result.status == 'success'


def test_damaged_zip(project, zipped, run):
    project.rows.clear()
    project.add('z.zip', b'this is not a zip file')
    assert 'could not be checked as a zip file' in errors(run())[0]


# ---------------------------------------------------------------------- failures

def test_failed_file_is_tried_again(three, run, s3):
    s3.errors['a.bin'] = [RuntimeError('network'), RuntimeError('network')]
    outcome = run()
    assert outcome.result.status == 'success' and errors(outcome) == []
    assert s3.uploads.index('sub/data file/a.bin') == 2  # after the other files


def test_gives_up_after_the_configured_attempts(three, run, hub, s3):
    three.config['retries'] = 2
    s3.errors['a.bin'] = [s3_error('AccessDenied') for _ in range(5)]
    outcome = run()
    assert len(s3.errors['a.bin']) == 3
    assert outcome.result.status == 'partial' and outcome.counts[-1] == (2, 1, 3)
    succeeded, messages, _skipped = hub.results['batch1']['a.bin']
    assert not succeeded and 'AccessDenied' in messages[0]


def test_nothing_uploaded_means_no_manifest(project, run, hub, s3):
    project.add('a.bin')
    s3.errors['a.bin'] = [s3_error('AccessDenied') for _ in range(3)]
    assert run().result.status == 'failed'
    assert len(hub.batches) == 1


def test_expired_credentials_are_replaced(project, run, s3, monkeypatch):
    from src.storage import Storage
    connections = []
    monkeypatch.setattr(Storage, 'connect', lambda self: (connections.append(1), setattr(self, 'client', s3)))
    project.add('a.bin')
    s3.errors['a.bin'] = [s3_error('ExpiredToken')]
    assert run().result.status == 'success'
    assert len(connections) == 2


@pytest.mark.parametrize('method', ['expected_version', 'file_config', 'create_batch'])
def test_data_hub_refuses_before_the_upload(three, run, hub, s3, method):
    hub.fail.add(method)
    outcome = run()
    assert outcome.result.status == 'failed'
    assert f'{method} refused' in outcome.result.message and 'Nothing was uploaded' in outcome.result.message
    assert s3.uploads == []


def test_result_cannot_be_sent(three, run, hub):
    hub.fail.add('update_batch')
    outcome = run()
    assert outcome.result.status == 'partial' and 'may not show as finished' in outcome.result.message


def test_batch_is_closed_after_an_unexpected_error(three, run, hub, monkeypatch):
    from src.storage import Storage

    def broken(_storage):
        raise RuntimeError('boom')
    monkeypatch.setattr(Storage, 'connect', broken)
    outcome = run()
    assert outcome.result.status == 'failed' and 'boom' in outcome.result.message
    assert all('boom' in messages[0] for _ok, messages, _skipped in hub.results['batch1'].values())


@pytest.mark.parametrize('version, status', [('4.3', 'success'), ('4.9.1', 'success'), ('3.0', 'success'),
                                             ('odd', 'success'), ('5.0', 'failed')])
def test_required_version(three, run, hub, version, status):
    hub.version = version
    assert run().result.status == status


# ---------------------------------------------------------------------- stopping

def test_stop_while_uploading(three, run, hub, s3):
    outcome = run(lambda job, action, name, part:
                  (action, name) == ('Uploading', 'folder/b.bin') and part > 0 and job.cancel())
    assert outcome.result.status == 'cancelled' and outcome.counts[-1] == (1, 0, 3)
    assert s3.uploads == ['sub/data file/a.bin']
    assert [ok for ok, _errors, _skipped in hub.results['batch1'].values()] == [True, False, False]


def test_stop_while_checking(three, run, hub):
    outcome = run(lambda job, action, name, part: job.cancel())
    assert outcome.result.status == 'cancelled' and hub.batches == []
    assert outcome.job.md5_cache.entries == {}  # no checksum of half a file


# ---------------------------------------------------------------------- resuming

@pytest.fixture
def large(project, small_parts):
    project.add('large.bin', bytes(range(250)) * 4)  # ten parts
    return project


def stop_halfway(job, action, _name, part):
    if action == 'Uploading' and part >= 550:
        job.cancel()


def test_next_run_continues_a_stopped_upload(large, run, s3):
    assert run(stop_halfway).result.status == 'cancelled'
    assert s3.sent_parts == [1, 2, 3, 4, 5]
    s3.sent_parts.clear()
    outcome = run()
    assert outcome.result.status == 'success'
    assert s3.sent_parts[:5] == [6, 7, 8, 9, 10]
    assert s3.objects['hub', 'sub/data file/large.bin'] == (large.data / 'large.bin').read_bytes()
    progress = [p for action, name, p in outcome.file_events if (action, name) == ('Uploading', 'large.bin')]
    assert progress[:2] == [0, 500] and progress[-1] == 1000


def test_resumed_part_does_not_count_as_speed(large, run):
    run(stop_halfway)
    timers = {}
    run(lambda job, action, name, part: timers.setdefault((action, name), job.timer))
    timer = timers['Uploading', 'large.bin']
    assert (timer.size, timer.done, timer.sent) == (1000, 1000, 500)
    assert timers['Uploading', 'files-final.tsv'] is not timer  # every file has its own


def stop_and_discard(job, action, _name, part):
    if action == 'Uploading' and part >= 550:
        job.cancel(discard=True)


def test_stop_and_discard(large, run, hub, s3):
    outcome = run(stop_and_discard)
    assert outcome.result.status == 'cancelled' and s3.multipart == {}
    assert 'parts of 1 file(s) were deleted' in outcome.result.message
    assert hub.results['batch1']['large.bin'][0] is False
    s3.sent_parts.clear()
    assert run().result.status == 'success'
    assert s3.sent_parts[:10] == list(range(1, 11))  # from the beginning


def test_stop_without_discarding_keeps_the_parts(large, run, s3):
    run(stop_halfway)
    assert len(s3.multipart['upload1']) == 5


def test_discard_includes_files_that_failed_earlier(large, run, s3):
    large.config['retries'] = 1
    s3.part_errors[3] = [RuntimeError('network')]
    large.add('next.bin', b'n' * 1000)
    outcome = run(lambda job, action, name, part:
                  (action, name) == ('Uploading', 'next.bin') and part >= 550 and job.cancel(discard=True))
    assert 'parts of 2 file(s) were deleted' in outcome.result.message and s3.multipart == {}


def test_discard_does_not_touch_finished_files(large, run, s3):
    path = large.add('small.bin', b'small')
    large.rows.reverse()  # the small file goes first
    run(stop_and_discard)
    assert s3.objects['hub', 'sub/data file/small.bin'] == path.read_bytes()


def test_discard_is_refused(large, run, hub, s3):
    s3.abort_error = s3_error('AccessDenied', 'AbortMultipartUpload')
    outcome = run(stop_and_discard)
    assert outcome.result.status == 'cancelled' and 'batch1' in hub.results
    assert 'could not be deleted' in outcome.result.message and 'AccessDenied' in outcome.result.message
    s3.sent_parts.clear()
    run()
    assert s3.sent_parts[:5] == [6, 7, 8, 9, 10]  # it can still be resumed


def test_retry_continues_in_the_same_run(large, run, s3):
    s3.part_errors[4] = [RuntimeError('network')]
    assert run().result.status == 'success'
    data_parts = s3.sent_parts[:10]
    assert sorted(data_parts) == list(range(1, 11))  # every part was sent once
    assert s3.objects['hub', 'sub/data file/large.bin'] == (large.data / 'large.bin').read_bytes()


def test_changed_file_is_not_mixed_with_the_old_one(large, run, s3):
    run(stop_halfway)
    s3.sent_parts.clear()
    large.rows.clear()
    path = large.add('large.bin', b'z' * 1000)  # the same size
    assert run().result.status == 'success'
    assert s3.sent_parts[:10] == list(range(1, 11))
    assert s3.objects['hub', 'sub/data file/large.bin'] == path.read_bytes()


# ------------------------------------------------------------------- data in S3

@pytest.fixture
def in_s3(three, s3):
    """The same project, with the data and manifests in the user's own bucket."""
    three.write_tsv(three.manifest.parent / 'sample.tsv', ['type', 'file.file_id'],
                    [{'type': 'sample', 'file.file_id': 'a.bin'}])

    def copy():
        three.save()
        for row in three.rows:
            path = three.data / row['file_name']
            s3.objects['mine', f'in/{row["file_name"]}'] = path.read_bytes()
        for path in three.manifest.parent.glob('*.tsv'):
            s3.objects['mine', f'lists/{path.name}'] = path.read_bytes()
        three.config.update(data='s3://mine/in/', manifest='s3://mine/lists/files.tsv')
    three.copy = copy
    return three


def test_data_from_s3(in_s3, run, hub, s3):
    in_s3.copy()
    outcome = run()
    assert outcome.result.status == 'success'
    assert s3.objects['hub', 'sub/data file/folder_b.bin'] == (in_s3.data / 'folder/b.bin').read_bytes()
    assert hub.batches[1] == ('metadata', ['files-final.tsv', 'sample-final.tsv'])
    assert ('Downloading', 'a.bin', 1000) in outcome.file_events
    assert list(pathlib.Path('tmp/download').rglob('*.bin')) == []  # temporary copies are deleted


def test_wrong_md5_in_s3_is_not_uploaded(in_s3, run, s3):
    in_s3.rows[0]['md5sum'] = '0' * 32
    in_s3.copy()
    outcome = run()
    assert outcome.result.status == 'partial' and outcome.counts[-1] == (2, 1, 3)
    assert 'has MD5' in errors(outcome)[0]
    assert ('hub', 'sub/data file/a.bin') not in s3.objects


def test_resuming_with_data_from_s3(large, run, s3):
    large.save()
    s3.objects['mine', 'large.bin'] = (large.data / 'large.bin').read_bytes()
    large.config['data'] = 's3://mine'
    assert run(stop_halfway).result.status == 'cancelled'
    s3.sent_parts.clear()
    assert run().result.status == 'success'
    assert s3.sent_parts[:5] == [6, 7, 8, 9, 10]


def test_missing_file_in_s3(in_s3, run, hub, s3):
    in_s3.copy()
    del s3.objects['mine', 'in/a.bin']
    outcome = run()
    assert outcome.result.status == 'failed' and 'does not exist in S3' in errors(outcome)[0]
    assert hub.batches == []
