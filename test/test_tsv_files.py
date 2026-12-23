import pytest

from src.errors import UploaderError
from src.tsv_files import final_name, read_tsv, write_tsv


def test_read_cleans_up(tmp_path):
    path = tmp_path / 'a.tsv'
    path.write_text('\ufeff name \tsize\t\n a b \t 1 \tignored\n\t\t\nshort\n', encoding='utf-8')
    assert read_tsv(path) == (['name', 'size'], [{'name': 'a b', 'size': '1'}, {'name': 'short', 'size': ''}])


def test_read_empty_file(tmp_path):
    path = tmp_path / 'a.tsv'
    path.touch()
    assert read_tsv(path) == ([], [])


def test_read_errors(tmp_path):
    path = tmp_path / 'a.tsv'
    path.write_bytes(b'name\n\xff\xfe\n')
    with pytest.raises(UploaderError, match='not UTF-8'):
        read_tsv(path)
    with pytest.raises(UploaderError, match='could not be read'):
        read_tsv(tmp_path / 'missing.tsv')


def test_write_and_read_back(tmp_path):
    path = tmp_path / 'a.tsv'
    rows = [{'name': 'é "quoted"', 'note': 'two\twords'}, {'name': 'b', 'note': ''}]
    write_tsv(path, ['name', 'note'], rows)
    assert read_tsv(path) == (['name', 'note'], rows)


def test_final_name():
    assert final_name('x.tsv.d/a.txt') == 'x.tsv.d/a-final.txt'
