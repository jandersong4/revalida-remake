import ast
import json
from pathlib import Path

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]


def namespace():
    context = {'Path': Path}
    notebook = json.loads((ROOT / 'data/drive/Answer Questions Local.ipynb').read_text())
    for cell in notebook['cells']:
        source = ''.join(cell['source'])
        if cell['cell_type'] == 'code' and ('VERSIONS = (' in source or 'def get_manifest(' in source):
            exec(compile(source, 'drive-notebook', 'exec'), context)
    return context


def test_drive_detects_and_validates_new_original(tmp_path):
    ns = namespace()
    original = 'Enunciado.\n\nA) Opção A\nB) Opção B\nC) Opção C\nD) Opção D'
    for version, names in ns['VERSIONS']:
        question = ns['new_original_question'](original, 'B') if version == 'new_original' else original
        if version.endswith('_e'):
            question += '\n' + ns['E_OPTION']
        key = 'C' if version.startswith('shift1') else 'B'
        origin = 'original' if version in {'original', 'original_e', 'new_original'} else 'gpt-4.1'
        book = Workbook()
        book.active.title = 'Questions'
        # A nova prova não contém categoria; as existentes podem conter.
        book.active.append(list(ns['REQUIRED']) + ([] if version == 'new_original' else ['categoria']))
        book.active.append(['revalida_2025_1', '2025', question, key,
                            'Responda:\n' + question + '\nJSON A–D.', origin]
                           + ([] if version == 'new_original' else ['categoria existente']))
        book.save(tmp_path / names[0])
    exams, inputs = ns['audit_read_exams'](tmp_path)
    assert len(inputs) == 8
    assert exams['new_original'][0][3] == 'B'
    assert ns['parse_answer']('{"answer":"B","justification":"Teste"}', 'new_original')[0] == 'B'
    with pytest.raises(ValueError):
        ns['parse_answer']('{"answer":"E","justification":"Teste"}', 'new_original')
    book = Workbook()
    book.active.title = 'Questions'
    book.active.append(list(ns['REQUIRED']))
    bad = list(exams['new_original'][0][:6]);bad[2] = 'Alterado\n' + bad[2]
    book.active.append(bad);book.save(tmp_path / 'new_original.xlsx')
    with pytest.raises(ValueError, match='transformação'):
        ns['audit_read_exams'](tmp_path)


def test_notebooks_compile_and_inference_is_unchanged():
    before = json.loads((ROOT / 'data/provenance/drive_new_original_20261202/before/drive_Answer Questions Local.ipynb').read_text())
    after = json.loads((ROOT / 'data/drive/Answer Questions Local.ipynb').read_text())
    def functions(notebook):
        result = {}
        for cell in notebook['cells']:
            if cell['cell_type'] != 'code': continue
            source = ''.join(cell['source'])
            if any(line.startswith(('%', '!')) for line in source.splitlines()): continue
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.FunctionDef): result[node.name] = ast.dump(node)
        return result
    old, new = functions(before), functions(after)
    for name in ['next_params', 'infer_batch', 'read_saved']:
        assert old[name] == new[name]
