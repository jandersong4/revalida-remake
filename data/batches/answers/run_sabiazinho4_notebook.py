"""Executa em série as células de Answer Questions.ipynb nas cinco provas."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pandas as pd
from src.answer_batch import teacher_question_path

ROOT = Path(__file__).resolve().parents[3]
NOTEBOOK = json.loads((ROOT / 'Answer Questions.ipynb').read_text(encoding='utf-8'))
VERSIONS = (
    ('original question.xlsx', 'original'),
    ('original question_E.xlsx', 'original_e'),
    ('gpt-4.1_shift1.xlsx', 'shift1'),
    ('gpt-4.1_shift1_e.xlsx', 'shift1_e'),
    ('gpt-4.1_from_answers.xlsx', 'from_answers'),
)


def source(index: int) -> str:
    return ''.join(NOTEBOOK['cells'][index]['source'])


def run_cell(index: int, context: dict) -> None:
    print(f'Célula {index}', flush=True)
    exec(compile(source(index), f'Answer Questions.ipynb:cell_{index}', 'exec'), context)


def configuration(filename: str, version: str) -> str:
    config = source(2)
    substitutions = {
        "PROVIDER = 'openai'": "PROVIDER = 'maritaca'",
        "MODEL = 'gpt-4.1' if PROVIDER == 'openai' else 'sabia-4'": "MODEL = 'sabiazinho-4'",
        "INPUT_XLSX = PROJECT_ROOT / 'data/Teacher Questions/2025/gpt-4.1/gpt-4.1_shift1_e.xlsx'":
            f"INPUT_XLSX = PROJECT_ROOT / '{teacher_question_path(ROOT, filename).relative_to(ROOT).as_posix()}'",
        "VERSION = 'shift1_e'": f"VERSION = '{version}'",
    }
    for old, new in substitutions.items():
        if config.count(old) != 1:
            raise RuntimeError(f'A configuração do notebook mudou: {old}')
        config = config.replace(old, new)
    return config


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    raise RuntimeError('Script histórico incompatível com o notebook de campanha atual; use Answer Questions.ipynb.')
    os.chdir(ROOT)
    completed = []
    for filename, version in VERSIONS:
        path = teacher_question_path(ROOT, filename)
        print(f'\n=== {version}: {filename} | sabiazinho-4 ===', flush=True)
        context: dict = {}
        run_cell(0, context)
        exec(compile(configuration(filename, version), 'Answer Questions.ipynb:cell_2', 'exec'), context)
        assert context['PROVIDER'] == 'maritaca'
        assert context['MODEL'] == 'sabiazinho-4'
        assert context['INPUT_XLSX'] == path and context['VERSION'] == version
        assert context['TEMPERATURE'] == 0 and context['REPLICATE_ID'] is None
        run_cell(3, context)
        run_cell(4, context)
        initial_manifest = json.loads((context['RUN_DIR'] / 'manifest.json').read_text())
        assert initial_manifest['request_count'] == 85
        assert initial_manifest['input_path'] == str(path)
        assert initial_manifest['model'] == 'sabiazinho-4'
        assert initial_manifest['provider'] == 'maritaca'
        assert initial_manifest['version'] == version
        runs = []
        for attempt in range(1, 4):
            print(f'Tentativa {attempt}: {version}', flush=True)
            run_cell(5, context)
            run_cell(6, context)
            info = context['info']
            if info['status'] != 'completed':
                raise RuntimeError(f'{version}: batch terminou em {info["status"]}; erros: {info["errors"][:3]}')
            run_cell(7, context)
            run_cell(8, context)
            runs.append(str(context['RUN_DIR'].relative_to(ROOT)))
            review = context['review']
            if not review['failed']:
                break
            if len(review['failed']) == 85 or attempt == 3:
                raise RuntimeError(f'{version}: {len(review["failed"])} falhas; pare e revise antes de reenviar')
            run_cell(9, context)
        result = Path(review['output_path'])
        assert result.parent.name == 'sabiazinho-4'
        output = pd.read_excel(result, sheet_name='Questions', dtype={'question ID': str})
        original = context['questions']
        assert len(output) == len(original) == 85
        for name in ('question ID', 'Revalida ID', 'question', 'correct_answer', 'prompt', 'model'):
            assert output[name].fillna('').astype(str).tolist() == original[name].fillna('').astype(str).tolist(), name
        assert output['answer'].isin(list('ABCDE' if version.endswith('_e') else 'ABCD')).all()
        assert output['justification'].notna().all()
        completed.append({'version': version, 'input': str(path.relative_to(ROOT)),
                          'input_sha256': digest(path), 'result': str(result.relative_to(ROOT)),
                          'result_sha256': digest(result), 'runs': runs})
        print(f'CONCLUÍDO {version}: 85/85 respostas | {result}', flush=True)
        (ROOT / 'data/results/2025/sabiazinho-4/execution_manifest.json').write_text(
            json.dumps({'provider': 'maritaca', 'model': 'sabiazinho-4', 'temperature': 0,
                        'completed': completed}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
