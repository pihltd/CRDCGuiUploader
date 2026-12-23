"""Reading and writing manifests and other tab-separated files."""
import csv
import os

from .errors import UploaderError


def read_tsv(path):
    """Return (column names, rows as dicts), without spaces around names and values."""
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f, delimiter='\t')
            columns = [name.strip() for name in next(reader, [])]
            rows = []
            for values in reader:
                if any(v.strip() for v in values):
                    values += [''] * (len(columns) - len(values))
                    rows.append({c: v.strip() for c, v in zip(columns, values) if c})
    except UnicodeDecodeError as e:
        raise UploaderError(f'{os.path.basename(path)} contains characters that are not UTF-8.') from e
    except (OSError, csv.Error) as e:
        raise UploaderError(f'{os.path.basename(path)} could not be read: {e}') from e
    return [c for c in columns if c], rows


def write_tsv(path, columns, rows):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, columns, delimiter='\t', restval='', extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def final_name(path):
    base, extension = os.path.splitext(path)
    return f'{base}-final{extension}'
