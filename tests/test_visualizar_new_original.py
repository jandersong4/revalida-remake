"""Verifica a classificação e a tabela do notebook sem gerar gráficos."""
import ast
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def test_new_original_is_distinct_and_visible_for_models_without_results(monkeypatch):
    notebook = json.loads((ROOT / 'Visualizar Resultados.ipynb').read_text())
    context = {}
    setup = ''.join(notebook['cells'][1]['source']).split('paths = sorted(', 1)[0]
    exec(compile(setup, 'visualizar-setup', 'exec'), context)
    folder = context['RESULTS_DIR'] / 'test-model'
    assert context['file_labels'](folder / 'test-model_new_original.xlsx') == ('test-model', 'New Original')
    assert context['file_labels'](folder / 'test-model_original.xlsx') == ('test-model', 'Original')
    assert context['file_labels'](folder / 'test-model_new_original__rep2.xlsx') == ('test-model', 'New Original')
    loader = ''.join(notebook['cells'][2]['source']).split('results = pd.concat(', 1)[0]
    exec(compile(loader, 'visualizar-loader', 'exec'), context)
    frame = pd.DataFrame({'question ID': ['q1', 'q2'], 'Revalida ID': ['2025'] * 2,
                          'correct_answer': ['A', 'B'], 'answer': ['A', 'E']})
    monkeypatch.setattr(pd, 'read_excel', lambda *args, **kwargs: frame.copy())
    new = context['load_result']('test-model', 'New Original', 'unused.xlsx')
    assert new['status'].tolist() == ['Acerto', 'Sem dado válido']
    original = new.copy()
    original['modelo'] = 'other-model'
    original['prova'] = 'Original'
    context['results'] = pd.concat([new, original], ignore_index=True)
    context['display'] = lambda *args: None
    exec(compile(''.join(notebook['cells'][4]['source']), 'visualizar-table', 'exec'), context)
    assert context['counts_table'].loc['test-model', 'New Original'] == '1 / 2'
    assert context['counts_table'].loc['other-model', 'New Original'] == '—'
    context['results'] = original
    exec(compile(''.join(notebook['cells'][4]['source']), 'visualizar-table-empty-version', 'exec'), context)
    assert context['counts_table'].loc['other-model', 'New Original'] == '—'


def test_notebook_syntax_and_nim_automatic_selection():
    for filename in ['Visualizar Resultados.ipynb', 'Answer Questions NVIDIA NIM.ipynb']:
        notebook = json.loads((ROOT / filename).read_text())
        for cell in notebook['cells']:
            source = ''.join(cell['source'])
            if cell['cell_type'] == 'code' and not any(line.startswith(('%', '!')) for line in source.splitlines()):
                ast.parse(source)
        if 'NIM' in filename:
            source = '\n'.join(''.join(c['source']) for c in notebook['cells'] if c['cell_type'] == 'code')
            assert 'SELECTED_VERSIONS = discover_versions(PROJECT_ROOT, DATASET)' in source
            assert 'incremental=DATASET == PILOT' in source
