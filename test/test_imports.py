"""Guards against circular imports."""
import ast
import pathlib
import subprocess
import sys

import pytest

PACKAGE = pathlib.Path(__file__).parent.parent / 'src'
MODULES = sorted(p.stem for p in PACKAGE.glob('*.py') if p.stem != '__init__')


def imports_of(module):
    tree = ast.parse((PACKAGE / f'{module}.py').read_text(encoding='utf-8'))
    return {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level and n.module}


@pytest.mark.parametrize('module', MODULES)
def test_module_can_be_imported_first(module):
    result = subprocess.run([sys.executable, '-c', f'import src.{module}'],
                            cwd=PACKAGE.parent, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_no_module_leads_back_to_itself():
    graph = {m: imports_of(m) for m in MODULES}

    def visit(module, path):
        assert module not in path, 'circular import: ' + ' -> '.join(path + [module])
        for other in graph[module]:
            visit(other, path + [module])

    for module in MODULES:
        visit(module, [])


def test_only_main_uses_the_window():
    assert [m for m in MODULES if 'main_window' in imports_of(m)] == []
