import pytest
from conftest import s3_error

from src.errors import UploaderError
from src.s3_tools import content_disposition, explain, object_size, split_s3_url


def raised(outer, inner, explicit):
    """An exception that was raised while handling another one."""
    try:
        try:
            raise inner
        except Exception as e:
            if explicit:
                raise outer from e
            raise outer
    except Exception as e:
        return e


def test_explain_s3_error():
    code, text = explain(s3_error('AccessDenied'))
    assert code == 'AccessDenied'
    assert text.startswith('S3 refused PutObject: AccessDenied (test).') and 'not allowed' in text


@pytest.mark.parametrize('explicit', [True, False])
def test_explain_finds_the_s3_error_inside_another(explicit):
    error = raised(RuntimeError('Failed to upload'), s3_error('SlowDown'), explicit)
    assert explain(error) == ('SlowDown', 'S3 refused PutObject: SlowDown (test)')


def test_explain_other_errors():
    assert explain(ValueError('odd')) == (None, 'ValueError: odd')
    assert explain(UploaderError('Plain words.')) == (None, 'Plain words.')


@pytest.mark.parametrize('url, expected', [
    ('s3://bucket/a/b.tsv', ('bucket', 'a/b.tsv')), ('s3://bucket/', ('bucket', '')), ('s3://bucket', ('bucket', '')),
])
def test_split_s3_url(url, expected):
    assert split_s3_url(url) == expected


def test_object_size(s3):
    s3.objects.update({('b', 'k'): b'12345', ('b', 'empty'): b''})
    assert object_size(s3, 'b', 'k') == 5
    assert object_size(s3, 'b', 'empty') == 0
    assert object_size(s3, 'b', 'missing') is None


def test_content_disposition():
    assert content_disposition('a.txt') == 'attachment; filename="a.txt"'
    header = content_disposition('é "1".txt')
    assert header.isascii()
    assert header == "attachment; filename=\"? _1_.txt\"; filename*=UTF-8''%C3%A9%20%221%22.txt"
