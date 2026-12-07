import csv
import json
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from src.build_enunciado_sentences import COUNT, SENTENCES, align, sha256, update
from src.generation_pilot import _same_generation_source
from src.datasets import source_rows


def test_align_preserves_literal_spacing_and_ends_before_options():
    stem = 'Antes [image_box] do teste.\n\nDepois do teste.'
    sentences = ['Antes do teste.', 'Depois do teste. A) Alternativa.']
    assert align(stem, sentences) == ['Antes [image_box] do teste.', '\n\nDepois do teste.']
    assert align('Uma sentença?', ['Uma sentença?']) == ['Uma sentença?']
    with pytest.raises(ValueError, match='diverge'):
        align('Dose 2,4 mg.', ['Dose 24 mg.'])


def test_update_fills_only_sentence_metadata_and_preserves_generation_resume(tmp_path: Path):
    data = tmp_path / 'data'
    (data / 'tmp').mkdir(parents=True)
    cp, xp = data / 'sample_questions.csv', data / 'sample_questions.xlsx'
    cid = 'revalida_2022_3'
    row = {'question_id': cid, 'revalida_id': '2022', 'question ID': cid, 'Revalida ID': '2022',
           'enunciado': 'Uma frase.  Outra frase.', SENTENCES: '', COUNT: '', 'correct_option': 'A'}
    with cp.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    wb = Workbook()
    wb.active.title = 'Sheet1'
    wb.active.append(list(row))
    wb.active.append(list(row.values()))
    wb.save(xp)
    wb.close()

    old_csv, old_xlsx = sha256(cp), sha256(xp)
    parts = ['Uma frase.', '  Outra frase.']
    provenance = update(tmp_path, [row], {cid: parts}, {}, {cid: 'test.conllu'}, [])
    manifest = json.loads(provenance.read_text())
    assert manifest['sha256_before'] == {'csv': old_csv, 'xlsx': old_xlsx}
    [updated] = source_rows(cp)
    assert updated == {**row, SENTENCES: json.dumps(parts), COUNT: '2'}
    check = load_workbook(xp, read_only=True)
    try:
        header, values = list(check['Sheet1'].values)
        assert dict(zip(header, values)) == {**updated, COUNT: 2}
    finally:
        check.close()

    assert _same_generation_source(tmp_path, old_csv)
    cp.write_text(cp.read_text().replace('Outra frase.', 'Outra oração.', 1))
    assert not _same_generation_source(tmp_path, old_csv)
