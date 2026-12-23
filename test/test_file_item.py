import pytest
from conftest import UUID

from src.file_item import FileItem, is_file_id, name_problems

GOOD = UUID + 'a'


def test_upload_name_has_no_folders():
    assert FileItem('a/b\\c.txt', '').upload_name == 'a_b_c.txt'


def test_items_do_not_share_errors():
    FileItem('a', '').errors.append('x')
    assert FileItem('b', '').errors == []


@pytest.mark.parametrize('value, omit_prefix, valid', [
    ('dg.4DFC/' + GOOD, False, True), (GOOD, True, True),
    (GOOD, False, False), ('dg.4DFC/' + GOOD, True, False),
    ('dg.4DFC/', False, False), ('', False, False), ('', True, False), ('nonsense', True, False),
    (GOOD.upper(), True, False), (GOOD.replace('-', ''), True, False),
    ('00000000-0000-0000-0000-000000000000', True, False),
])
def test_file_ids(value, omit_prefix, valid):
    assert is_file_id(value, omit_prefix) is valid


@pytest.mark.parametrize('name, expected', [
    ('a.txt', None), ('folder/a b-é.txt', None), ('x' * 255, None),
    ('/a.txt', 'absolute'), ('\\a.txt', 'absolute'), ('x' * 256, '255'),
    ('a*.txt', 'must not contain'), ('a|b', 'must not contain'), ('a:b', 'must not contain'),
])
def test_file_names(name, expected):
    problems = name_problems(name)
    assert len(problems) == (1 if expected else 0)
    assert not expected or expected in problems[0]
