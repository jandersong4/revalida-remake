"""Retoma, consolida e verifica os cinco batches de sabiazinho-4."""

from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep

import pandas as pd

from src.answer_batch import (
    TERMINAL, batch_id, download_run, load_input, merge_run, prepare_retry,
    status_run, submit_run, teacher_question_path, resolve_input_path,
)

ROOT = Path(__file__).resolve().parents[3]
VERSIONS = (
    ('original question.xlsx', 'original'),
    ('original question_E.xlsx', 'original_e'),
    ('gpt-4.1_shift1.xlsx', 'shift1'),
    ('gpt-4.1_shift1_e.xlsx', 'shift1_e'),
    ('gpt-4.1_from_answers.xlsx', 'from_answers'),
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def latest_run(filename: str) -> Path:
    runs = []
    for path in (ROOT / 'data/batches/answers').glob('*/maritaca/sabiazinho-4/*/manifest.json'):
        manifest = json.loads(path.read_text())
        if (manifest.get('replicate_id') is None
                and manifest.get('version') == dict(VERSIONS)[filename]
                and resolve_input_path(ROOT, manifest['input_path'], manifest['input_sha256']).is_file()):
            runs.append(path.parent)
    if not runs:
        raise FileNotFoundError(f'Nenhuma execução para {filename}')
    return sorted(runs)[-1]


def verify_result(filename: str, version: str, result: Path) -> dict:
    source = teacher_question_path(ROOT, filename)
    left = load_input(source)
    right = pd.read_excel(result, sheet_name='Questions', dtype={'question ID': str})
    if len(left) != len(right) or len(right) != 85:
        raise RuntimeError(f'{version}: contagem de linhas divergente')
    for column in ('question ID', 'Revalida ID', 'question', 'correct_answer', 'prompt', 'model'):
        if left[column].fillna('').astype(str).tolist() != right[column].fillna('').astype(str).tolist():
            raise RuntimeError(f'{version}: coluna de entrada alterada: {column}')
    allowed = list('ABCDE' if version.endswith('_e') else 'ABCD')
    if not right['answer'].isin(allowed).all() or not right['justification'].notna().all():
        raise RuntimeError(f'{version}: respostas incompletas ou inválidas')
    return {'version': version, 'input': str(source.relative_to(ROOT)),
            'input_sha256': digest(source), 'result': str(result.relative_to(ROOT)),
            'result_sha256': digest(result), 'rows': len(right)}


def main() -> None:
    os.chdir(ROOT)
    active = {version: latest_run(filename) for filename, version in VERSIONS}
    attempts = {version: 1 for _, version in VERSIONS}
    previous = {}
    done = {}
    failed = {}
    while active:
        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            futures = {version: pool.submit(status_run, run) for version, run in active.items()}
            infos = {version: future.result() for version, future in futures.items()}
        for filename, version in VERSIONS:
            if version not in active:
                continue
            run = active[version]
            info = infos[version]
            counts = info['request_counts'] or {}
            signature = (info['status'], counts.get('completed'), counts.get('failed'), counts.get('total'))
            if previous.get(version) != signature:
                print(version, signature, 'batch', batch_id(run), flush=True)
                previous[version] = signature
            if info['status'] not in TERMINAL:
                continue
            if info['status'] in ('failed', 'cancelled') and not counts.get('completed'):
                failed[version] = f'{info["status"]}: {info["errors"][:3]}'
                active.pop(version)
                continue
            try:
                download_run(run)
                review = merge_run(run)
                if not review['failed']:
                    done[version] = verify_result(filename, version, Path(review['output_path']))
                    active.pop(version)
                    print('CONCLUÍDO', version, '85/85', flush=True)
                elif len(review['failed']) == 85 or attempts[version] >= 3:
                    failed[version] = f'{len(review["failed"])} itens falhos em {run}'
                    active.pop(version)
                else:
                    retry = prepare_retry(run, project_root=ROOT)
                    attempts[version] += 1
                    active[version] = retry
                    previous.pop(version, None)
                    print('REENVIO', version, len(review['failed']), 'IDs', submit_run(retry), flush=True)
            except Exception as exc:
                failed[version] = f'{type(exc).__name__}: {exc}'
                active.pop(version)
        folder = ROOT / 'data/results/2025/sabiazinho-4'
        if done:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'execution_manifest.json').write_text(
                json.dumps({'provider': 'maritaca', 'model': 'sabiazinho-4',
                            'temperature': 0, 'completed': list(done.values()),
                            'failures': failed}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if active:
            sleep(10)
    print('FINAL', json.dumps({'completed': list(done), 'failed': failed}, ensure_ascii=False), flush=True)
    if failed:
        raise RuntimeError('Uma ou mais versões não terminaram com 85 respostas')


if __name__ == '__main__':
    main()
