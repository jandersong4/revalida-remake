"""Geração determinística aprovada: python3 -m src.build_new_original."""

import hashlib
import json
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

from src import answer_batch as batch
from src.answer_campaign import discover_versions, validate_teacher_campaign
from src.datasets import PILOT, source_rows

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def build():
    destination = ROOT / 'data/Teacher Questions/new_original.xlsx'
    provenance = ROOT / 'data/provenance/new_original'
    if destination.exists() or provenance.exists():
        raise FileExistsError('Edição new_original já existe; preservar a publicação.')
    inputs = [ROOT / p for p in (
        'data/sample_questions.csv', 'data/sample_questions.xlsx',
        'data/Teacher Questions/original question.xlsx',
        'data/Teacher Questions/original question_E.xlsx',
        'Specs/New Original.md', 'src/build_new_original.py',
        'src/export_sample.mjs', 'src/answer_batch.py')]
    hashes = {str(p.relative_to(ROOT)): sha(p) for p in inputs}
    original = batch.load_input(inputs[2], 'Questions')
    batch.validate_input(original, version='original', multi_year=True)
    source = source_rows(inputs[0])
    assert len(source) == len(original) == 432
    assert len({(r['question ID'], r['Revalida ID']) for r in source}) == 432
    records, audit = [], []
    for item, (_, row) in zip(source, original.iterrows()):
        cid, year = item['question ID'], item['Revalida ID']
        assert cid and year
        assert (cid, year) == (row['question ID'], str(row['Revalida ID']))
        answer = item['correct_option']
        assert answer == row['correct_answer'] and answer in set('ABCD')
        options = {letter: item[letter].strip().replace('*', '') for letter in 'ABCD'}
        stem = item['enunciado'].strip().replace('*', '')
        before = stem + '\n\n' + '\n'.join(f'{k}) {options[k]}' for k in 'ABCD')
        assert before == row['question'] and row['model'] == 'original'
        assert row['prompt'] == batch.E_PROMPT_PREFIX + before + batch.AD_PROMPT_SUFFIX
        options[answer] = batch.NEW_ORIGINAL_OPTION
        question = stem + '\n\n' + '\n'.join(f'{k}) {options[k]}' for k in 'ABCD')
        assert question == batch.new_original_question(before, answer)
        prompt = batch.E_PROMPT_PREFIX + question + batch.AD_PROMPT_SUFFIX
        records.append([cid, year, question, answer, prompt, 'original'])
        audit.append({'question ID': cid, 'Revalida ID': year, 'letter': answer,
                      'removed_source_text': item[answer],
                      'removed_published_text': item[answer].strip().replace('*', ''),
                      'inserted_text': batch.NEW_ORIGINAL_OPTION,
                      'original_question_sha256': text_sha(before),
                      'new_question_sha256': text_sha(question)})
    stage = ROOT / 'data/tmp/new_original_build'
    stage.mkdir(parents=True, exist_ok=False)
    book = {'headers': list(batch.REQUIRED), 'rows': records, 'sheet': 'Questions'}
    (stage / 'books.json').write_text(json.dumps({'new_original.xlsx': book}, ensure_ascii=False))
    runtime = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
    (stage / 'node_modules').symlink_to(runtime.parent.parent / 'node_modules', target_is_directory=True)
    exporter = inputs[6].read_text().replace('  const preview =', '  workbook.recalculate();\n  const preview =')
    (stage / 'export.mjs').write_text(exporter)
    subprocess.run([str(runtime), str(stage / 'export.mjs')], cwd=stage, check=True)
    output = stage / 'new_original.xlsx'
    workbook = load_workbook(output, read_only=True)
    try:
        assert workbook.sheetnames == ['Questions']
        actual = [list(row) for row in workbook['Questions'].values]
        assert actual == [book['headers'], *records]
    finally:
        workbook.close()
    frame = batch.load_input(output, 'Questions')
    batch.validate_input(frame, version='new_original', multi_year=True)
    assert all(sha(ROOT / path) == digest for path, digest in hashes.items())
    provenance.mkdir(parents=True)
    manifest = {
        'dataset': PILOT, 'version': 'new_original', 'edition': 1,
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'authorization': 'Pedido explícito do usuário para gerar conforme a especificação, em 27/11/2026.',
        'sources_sha256': hashes, 'row_count': len(records),
        'counts_by_year': dict(Counter(r[1] for r in records)),
        'counts_by_correct_answer': dict(Counter(r[3] for r in records)),
        'replacement': batch.NEW_ORIGINAL_OPTION,
        'normalization': 'strip nos campos; remoção de *; enunciado, linha em branco, alternativas A–D.',
        'clinical_review': {'status': 'pending', 'required_before_llm_application': True},
        'structural_checks': {'source_alignment': True, 'only_keyed_option_replaced': True,
                              'xlsx_roundtrip_all_cells': True, 'sources_unchanged': True},
        'output': str(destination.relative_to(ROOT)), 'output_sha256': sha(output),
        'items': audit,
    }
    # Publicação sem sobrescrita; falha posterior remove apenas os novos artefatos.
    published = False
    try:
        os.link(output, destination)
        published = True
        validate_teacher_campaign(ROOT, versions=('new_original',), dataset=PILOT)
        assert 'new_original' in discover_versions(ROOT, PILOT)
        manifest['structural_checks']['answer_questions_preflight'] = True
        manifest['structural_checks']['automatic_discovery'] = True
        (provenance / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        (provenance / 'preview.png').write_bytes((stage / 'new_original.xlsx.png').read_bytes())
    except Exception:
        if published:
            destination.unlink()
        raise
    print(json.dumps({k: manifest[k] for k in ('output', 'output_sha256', 'row_count', 'counts_by_correct_answer', 'clinical_review')}, ensure_ascii=False))


if __name__ == '__main__':
    build()
