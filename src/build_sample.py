"""Prepare and verify the initial pilot locally. Run with python3 -m src.build_sample."""

import csv
import hashlib
import json
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from src import answer_batch as batch
from src.answer_campaign import AD_PROMPT_SUFFIX
from src.datasets import HISTORICAL, PILOT, source_path, source_rows, teacher_dir

ROOT = Path(__file__).resolve().parents[1]
YEARS = tuple(str(y) for y in range(2025, 2020, -1))
EXPECTED = dict(zip(YEARS, (85, 88, 89, 86, 84)))
ITEM_FIELDS = ('enunciado', *'ABCD')
COLUMNS = ('question_number', *ITEM_FIELDS, 'image_count', 'table', 'images',
           'correct_option', 'question_id', 'revalida_id', 'enunciado__sentences',
           'enunciado__sentences_count', 'categoria', 'question ID', 'Revalida ID')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(row):
    return row['question_id'], row['revalida_id']


def eligibility(row):
    reasons = []
    if row['table'].strip():
        reasons.append('table')
    if (row['image_count'].strip() not in ('', '0') or row['images'].strip()
            or any('[image_box]' in row[k].lower() for k in ITEM_FIELDS)):
        reasons.append('image')
    if row['correct_option'] not in set('ABCD'):
        reasons.append('invalid_or_missing_key')
    reasons.extend(f'empty_{k}' for k in ITEM_FIELDS if not row[k].strip())
    return reasons


def build():
    general = ROOT / 'data/all_questions.csv'
    historical = source_path(ROOT, HISTORICAL)
    sources = (general, historical, source_path(ROOT, HISTORICAL, 'xlsx'))
    source_hashes = {str(p.relative_to(ROOT)): digest(p) for p in sources}
    historical_rows = {identity(r): r for r in source_rows(historical)}
    candidates = [r for r in source_rows(general) if r['revalida_id'] in YEARS]
    if len(candidates) != 500 or len({identity(r) for r in candidates}) != 500:
        raise ValueError('Origem inesperada para a primeira edição do piloto.')
    selected, excluded, differences = [], [], []
    for supplied in sorted(candidates, key=lambda r: (-int(r['revalida_id']), int(r['question_number']))):
        cid, year = identity(supplied)
        if not cid or not year:
            raise ValueError('Item sem identificação.')
        row = historical_rows[(cid, year)] if year == HISTORICAL else supplied
        reasons = eligibility(row)
        if year == HISTORICAL and reasons != eligibility(supplied):
            raise ValueError(f'Triagem divergente entre fontes de 2025: {cid}')
        audit = {'question ID': cid, 'Revalida ID': year,
                 'source': str((historical if year == HISTORICAL else general).relative_to(ROOT))}
        if reasons:
            excluded.append({**audit, 'reasons': reasons})
            continue
        changed = {k: {'selected': row[k], 'all_questions': supplied[k]}
                   for k in (*ITEM_FIELDS, 'correct_option') if row[k] != supplied[k]}
        if changed:
            differences.append({**audit, 'fields': changed})
        selected.append((audit, {**{k: row.get(k, '') for k in COLUMNS},
                                     'question ID': cid, 'Revalida ID': year}))
    counts = Counter(r['Revalida ID'] for _, r in selected)
    if dict(counts) != EXPECTED or len(excluded) != 68 or len(differences) != 2:
        raise ValueError('A triagem diverge das contagens aprovadas para o piloto.')
    rows = [[r[k] for k in COLUMNS] for _, r in selected]
    targets = {
        'sample_questions.xlsx': source_path(ROOT, PILOT, 'xlsx'),
        'sample_questions.csv': source_path(ROOT, PILOT),
        'original question.xlsx': teacher_dir(ROOT, PILOT) / 'original question.xlsx',
        'original question_E.xlsx': teacher_dir(ROOT, PILOT) / 'original question_E.xlsx',
        'manifest.json': ROOT / 'data/provenance/sample_questions/manifest.json',
    }
    if any(p.exists() for p in targets.values()):
        raise FileExistsError('Já existem artefatos do piloto. Preserve a edição publicada.')
    books = {'sample_questions.xlsx': {'headers': list(COLUMNS), 'rows': rows, 'sheet': 'Sheet1'}}
    for filename, with_e in [('original question.xlsx', False), ('original question_E.xlsx', True)]:
        questions = []
        for _, row in selected:
            question = (row['enunciado'].strip() + '\n\n'
                        + '\n'.join(f'{k}) {row[k].strip()}' for k in 'ABCD')).replace('*', '')
            if with_e:
                question += '\n' + batch.E_OPTION
            prompt = batch.build_e_prompt(question) if with_e else batch.E_PROMPT_PREFIX + question + AD_PROMPT_SUFFIX
            questions.append([row['question ID'], row['Revalida ID'], question, row['correct_option'], prompt, 'original'])
        books[filename] = {'headers': list(batch.REQUIRED), 'rows': questions, 'sheet': 'Questions'}

    with TemporaryDirectory(dir=ROOT / 'data/tmp', prefix='sample-build-') as dirname:
        stage = Path(dirname)
        (stage / 'books.json').write_text(json.dumps(books, ensure_ascii=False), encoding='utf-8')
        runtime = Path(os.environ.get('REVALIDA_WORKSPACE_NODE', Path.home() /
                       '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'))
        (stage / 'node_modules').symlink_to(runtime.parents[1] / 'node_modules', target_is_directory=True)
        author = stage / 'export.mjs'
        author.write_bytes(Path(__file__).with_name('export_sample.mjs').read_bytes())
        subprocess.run([str(runtime), str(author)], check=True, cwd=stage)
        filename = 'sample_questions.csv'
        with (stage / filename).open('w', encoding='utf-8', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow(COLUMNS)
            writer.writerows(rows)
        for name, book in books.items():
            with_xlsx = load_workbook(stage / name, read_only=True)
            try:
                actual = [[x if x is not None else '' for x in row]
                          for row in with_xlsx[book['sheet']].values]
                if actual != [book['headers'], *book['rows']]:
                    raise ValueError(f'XLSX difere dos dados preparados: {name}')
            finally:
                with_xlsx.close()
        if list(source_rows(stage / filename)) != [r for _, r in selected]:
            raise ValueError('CSV difere dos dados preparados.')
        if any(digest(ROOT / p) != sha for p, sha in source_hashes.items()):
            raise RuntimeError('Fonte mudou durante a construção.')
        manifest = {'dataset': PILOT, 'edition': 1, 'created_at_utc': datetime.now(timezone.utc).isoformat(),
                    'candidate_count': len(candidates), 'selected_count': len(selected), 'excluded_count': len(excluded),
                    'rules': 'Specs/Spec 1.md e triagem ampliada do piloto',
                    'sources_sha256': source_hashes, 'counts_by_year': counts,
                    'selected': [a for a, _ in selected], 'excluded': excluded,
                    'text_differences_2025': differences,
                    'active_versions': ['original', 'original_e'],
                    'outputs_sha256': {str(p.relative_to(ROOT)): digest(stage / name)
                                       for name, p in targets.items() if name != 'manifest.json'}}
        (stage / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                             encoding='utf-8')
        published = []
        try:
            for name, destination in targets.items():
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.link(stage / name, destination)
                published.append(destination)
        except OSError:
            for destination in published:
                destination.unlink()
            raise


if __name__ == '__main__':
    build()
