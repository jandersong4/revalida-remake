import json
import re
from pathlib import Path

import openpyxl

ROOT = Path('/home/janderson/Documentos/revalida-remake')
TESTS = ROOT / 'data/tests/2025'
RESULTS = ROOT / 'data/results/2025'
VERSIONS = {
    'original': 'original question.xlsx',
    'original_e': 'original question_E.xlsx',
    'shift1': 'GPT-4.1_shift_1.xlsx',
    'shift1_e': 'GPT-4.1_shift_1_E.xlsx',
    'from_answers': 'GPT-4.1_from_answers.xlsx',
}


def rows_by_id(path):
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = workbook.active.iter_rows(values_only=True)
    headers = next(rows)
    data = {row[0]: dict(zip(headers, row)) for row in rows if row[0]}
    workbook.close()
    return data


def parts(question):
    matches = list(re.finditer(r'(?m)^\s*([A-E])\)\s*', question))
    if not matches:
        raise ValueError('Alternativas não encontradas')
    stem = question[:matches[0].start()].strip()
    options = {}
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(question)
        options[match.group(1)] = question[match.start():end].strip()
    return stem, options


tests = {version: rows_by_id(TESTS / name) for version, name in VERSIONS.items()}
results = {version: rows_by_id(RESULTS / f'gpt-4.1-mini_{version}.xlsx') for version in VERSIONS}
ids = set.intersection(*(set(data) for data in [*tests.values(), *results.values()]))
assert len(ids) == 85, len(ids)
wrong = sorted(
    (qid for qid in ids if all(
        str(results[v][qid]['answer']).strip() != str(tests[v][qid]['correct_answer']).strip()
        for v in VERSIONS
    )),
    key=lambda qid: int(qid.rsplit('_', 1)[1]),
)
assert wrong == ['revalida_2025_42', 'revalida_2025_80', 'revalida_2025_98'], wrong

items = []
for qid in wrong:
    stems = {}
    checks = {}
    for version in VERSIONS:
        stem, options = parts(tests[version][qid]['question'])
        stems[version] = stem
        checks[version] = options
        assert tests[version][qid]['correct_answer'] == results[version][qid]['correct_answer']
    shared = checks['original']
    assert list(shared) == ['A', 'B', 'C', 'D']
    for version in ('shift1', 'from_answers'):
        assert checks[version] == shared, (qid, version)
    for version, base in (('original_e', 'original'), ('shift1_e', 'shift1')):
        assert stems[version] == stems[base], (qid, version)
        assert {k: v for k, v in checks[version].items() if k != 'E'} == shared
        assert checks[version]['E'] == 'E) Nenhuma das alternativas anteriores está correta.'
    items.append({
        'id': qid,
        'number': int(qid.rsplit('_', 1)[1]),
        'stems': {v: stems[v] for v in ('original', 'shift1', 'from_answers')},
        'options': shared,
        'option_e': checks['original_e']['E'],
        'results': {v: {
            'gold': tests[v][qid]['correct_answer'],
            'mini': results[v][qid]['answer'],
        } for v in VERSIONS},
    })

out = ROOT / '.deck-build/mini-all-wrong.json'
out.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
print(f'{len(items)} items: {", ".join(str(item["number"]) for item in items)}')
print(out)
