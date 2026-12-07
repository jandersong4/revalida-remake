"""Reuse validated answers by item identity and exact model input."""

import json
import os
import shutil
import uuid
from pathlib import Path

import pandas as pd

from src import answer_batch as batch
from src.datasets import HISTORICAL
from src.model_paths import migrated_path


def read_answers(path, source, version):
    if not path.is_file():
        return {}
    frame = pd.read_excel(path, sheet_name='Questions', dtype={'question ID': str})
    columns = {*batch.REQUIRED, 'answer', 'justification', 'Version'}
    if not columns <= set(frame) or frame['question ID'].duplicated().any() or not frame['Version'].eq(version).all():
        raise ValueError(f'Resultado incompatível com {version}: {path}')
    fields = ('Revalida ID', 'question', 'correct_answer', 'prompt', 'model')
    expected = source.set_index('question ID')
    letters = batch.answer_schema(version)['json_schema']['schema']['properties']['answer']['enum']
    answers = {}
    for row in frame.to_dict('records'):
        cid = row['question ID']
        if cid not in expected.index or any(str(row[k]) != str(expected.at[cid, k]) for k in fields):
            continue
        if row['answer'] in letters and isinstance(row['justification'], str) and row['justification'].strip():
            answers[cid] = [row['answer'], row['justification']]
    return answers


def collect(root, destination, source, version, model_id, *, history=True, nim_config=None):
    historical = root / 'data/results' / HISTORICAL / destination.parent.name / destination.name
    marker = historical.parent / 'model_identity.json'
    verified_history = history and marker.is_file() and json.loads(marker.read_text())['model_id'] == model_id
    if verified_history and nim_config is not None:
        fields = ('base_url', 'temperature', 'seed', 'max_tokens', 'enable_thinking', 'response_format')
        verified_history = any(
            item.get('model') == model_id and version in item.get('versions', {})
            and migrated_path(root, item['versions'][version]['output_path']) == historical
            and all(item.get('config', {}).get(k) == nim_config.get(k) for k in fields)
            for item in (json.loads(p.read_text()) for p in historical.parent.glob('nim_campaign*.json'))
        )
    answers, provenance = {}, []
    for path in ([historical] if verified_history else []) + [destination]:
        selected = read_answers(path, source, version)
        if selected:
            answers.update(selected)
            provenance.append({'path': str(path), 'sha256': batch._hash(path), 'ids': list(selected)})
    return answers, provenance


def snapshot(root, path):
    if not path.is_file():
        return None
    digest = batch._hash(path)
    copy = root / 'data/provenance/answers_incremental' / digest / path.relative_to(root)
    copy.parent.mkdir(parents=True, exist_ok=True)
    if not copy.exists():
        shutil.copy2(path, copy)
    if batch._hash(copy) != digest:
        raise RuntimeError(f'Cópia divergente: {copy}')
    return {'path': str(copy), 'sha256': digest}


def output_frame(source, version, answers):
    result = source.drop(columns=['categoria'], errors='ignore').copy()
    values = [answers.get(cid, [None, None]) for cid in source['question ID']]
    result['answer'] = [a for a, _ in values]
    result['justification'] = [j for _, j in values]
    result['Version'] = version
    if 'categoria' in source:
        result['categoria'] = source['categoria'].values
    return result


def write_result(path, frame):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.stem}.{uuid.uuid4().hex}.xlsx')
    try:
        with pd.ExcelWriter(temporary, engine='openpyxl') as writer:
            frame.to_excel(writer, sheet_name='Questions', index=False)
            for row in writer.sheets['Questions'].iter_rows():
                for cell in row:
                    if cell.data_type == 'f':
                        cell.data_type = 's'
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
