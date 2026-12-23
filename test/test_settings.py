import pytest

from src.settings import load_settings


def test_reads_a_complete_file(project):
    project.config.update(retries=5, overwrite=True, dryrun=False)
    settings, _rows, problems = load_settings(project.save())
    assert problems == []
    assert (settings.api_url, settings.submission, settings.type) == ('https://hub.test/graphql', 'S1', 'data file')
    assert (settings.retries, settings.overwrite, settings.dryrun) == (5, True, False)


def test_defaults(project):
    settings, _rows, problems = load_settings(project.save())
    assert problems == []
    assert (settings.retries, settings.overwrite, settings.dryrun, settings.bypass_archive_validation) \
        == (3, False, False, False)


def test_empty_values_count_as_not_set(project):
    project.config.update(archive_manifest=None, retries=None, overwrite=None)
    settings, _rows, problems = load_settings(project.save())
    assert problems == []
    assert (settings.archive_manifest, settings.retries, settings.overwrite) == ('', 3, False)


def test_token_is_hidden(project):
    _settings, rows, _problems = load_settings(project.save())
    assert 'secret-token' not in str(rows)
    assert dict(rows)['API token'].endswith('1234')


def test_short_token_is_hidden_completely(project):
    project.config['token'] = 'abc123'
    assert '123' not in dict(load_settings(project.save())[1])['API token']


def test_unknown_settings_are_shown(project):
    project.config['favourite'] = 'blue'
    assert ('favourite', 'blue') in load_settings(project.save())[1]


@pytest.mark.parametrize('text, expected', [
    ('', 'no "Config:" section'), ('other: 1', 'no "Config:" section'), ('Config:', 'no "Config:" section'),
    ('Config: [', 'not valid YAML'),
])
def test_unusable_files(tmp_path, text, expected):
    path = tmp_path / 'bad.yml'
    path.write_text(text)
    settings, rows, problems = load_settings(str(path))
    assert settings is None and rows == []
    assert expected in problems[0]


def test_missing_file():
    assert 'could not be read' in load_settings('nowhere.yml')[2][0]


@pytest.mark.parametrize('key', ['api-url', 'token', 'submission', 'type', 'data', 'manifest'])
def test_required_settings(project, key):
    del project.config[key]
    assert f'"{key}" is missing.' in load_settings(project.save())[2]


@pytest.mark.parametrize('key, value, expected', [
    ('type', 'pictures', '"type" must be'), ('data', '/no/such/folder', 'data folder does not exist'),
    ('manifest', '/no/such.tsv', 'manifest file does not exist'),
    ('archive_manifest', '/no/such.tsv', 'archive manifest file does not exist'),
    ('retries', 'many', '"retries" must be'), ('dryrun', 'maybe', '"dryrun" must be'),
])
def test_wrong_values(project, key, value, expected):
    project.config[key] = value
    problems = load_settings(project.save())[2]
    assert len(problems) == 1 and expected in problems[0]


def test_metadata_needs_no_manifest(project):
    project.config['type'] = 'metadata'
    del project.config['manifest']
    assert load_settings(project.save())[2] == []


def test_s3_locations(project):
    project.config.update(data='s3://bucket/folder', manifest='s3://bucket/files.tsv')
    settings, _rows, problems = load_settings(project.save())
    assert problems == [] and settings.data_in_s3
    project.config['type'] = 'metadata'
    assert 'not from S3' in load_settings(project.save())[2][0]
