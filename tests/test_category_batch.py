import csv
import json
import shutil
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

from src.category_batch import prepare_run, read_sources, merge_run, prepare_retry, submit_run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path):
    project = tmp_path / 'project'
    (project / 'data').mkdir(parents=True)
    (project / 'Specs').mkdir()
    for name in ('2025.csv', '2025.xlsx'):
        shutil.copy2(ROOT / 'data' / name, project / 'data' / name)
    shutil.copy2(ROOT / 'Specs' / 'Spec 11.md', project / 'Specs' / 'Spec 11.md')
    csv_path = project / 'data/2025.csv'
    csv.field_size_limit(sys.maxsize)
    with csv_path.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    with csv_path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({**row, 'categoria': ''} for row in rows)
    xlsx_path = project / 'data/2025.xlsx'
    workbook = load_workbook(xlsx_path)
    sheet = workbook['Sheet1']
    index = [cell.value for cell in sheet[1]].index('categoria') + 1
    for row in range(2, sheet.max_row + 1):
        sheet.cell(row, index).value = None
    workbook.save(xlsx_path)
    workbook.close()
    return project


def test_category_batch_prepare_merge_and_retry(project):
    original = read_sources(project)
    ids = original['ids'][:2]
    run = prepare_run(project, selected_ids=ids)
    requests = [json.loads(line) for line in (run / 'requests.jsonl').read_text().splitlines()]
    assert [r['custom_id'] for r in requests] == ids
    assert all(r['body']['reasoning_effort'] == 'high' and 'temperature' not in r['body'] for r in requests)
    assert all('correct_option' not in r['body']['messages'][0]['content'] for r in requests)
    with pytest.raises(RuntimeError, match='não reconciliada'):
        prepare_run(project, selected_ids=ids)

    output = [
        {'custom_id': ids[1], 'response': {'status_code': 200, 'body': {'choices': [
            {'finish_reason': 'stop', 'message': {'content': '{"categoria":"Cirurgia Geral"}'}}]}}},
        {'custom_id': ids[0], 'response': {'status_code': 200, 'body': {'choices': [
            {'finish_reason': 'stop', 'message': {'content': '{"categoria":"Outra"}'}}]}}},
    ]
    (run / 'output.jsonl').write_text('\n'.join(map(json.dumps, output)) + '\n')
    manifest_path = run / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest.update(status='completed', downloaded_at='fixture')
    manifest_path.write_text(json.dumps(manifest))
    review = merge_run(run)
    assert review['accepted'] == {ids[1]: 'Cirurgia Geral'}
    assert ids[0] in review['failed']
    assert review['pending_count'] == 99
    updated = read_sources(project)
    assert updated['csv_rows'][1]['categoria'] == 'Cirurgia Geral'
    assert updated['xlsx_rows'][1]['categoria'] == 'Cirurgia Geral'
    assert updated['csv_rows'][0]['categoria'] == ''
    assert (project / 'data/provenance/categories_2025' / run.name / 'before.csv').exists()
    retry = prepare_retry(run)
    assert json.loads((retry / 'manifest.json').read_text())['selected_ids'] == [ids[0]]


def test_submit_recovers_pre_upload_interruption(project, monkeypatch):
    run = prepare_run(project, selected_ids=read_sources(project)['ids'][:1])
    manifest_path = run / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['status'] = 'submitting'
    manifest_path.write_text(json.dumps(manifest))

    class Obj:
        def __init__(self, **values):
            self.__dict__.update(values)

    class FakeAPI:
        api_key = 'test-key'
        client = None

        def upload_batch_input_file(self, path):
            assert path.name == 'requests.jsonl'
            return Obj(id='file-test')

        def create_batch(self, uploaded, **kwargs):
            assert uploaded.id == 'file-test'
            assert kwargs['batch_name'] == run.name
            return Obj(id='batch-test', status='validating')

    monkeypatch.setattr('src.category_batch._api', lambda _: FakeAPI())
    assert submit_run(run) == 'batch-test'
    assert submit_run(run) == 'batch-test'
    assert json.loads(manifest_path.read_text())['input_file_id'] == 'file-test'


def test_superseded_run_allows_new_prepare_and_cannot_merge(project):
    run = prepare_run(project, selected_ids=read_sources(project)['ids'][:1])
    path = run / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest['superseded_at'] = '2026-11-17T20:39:42+00:00'
    manifest['status'] = 'cancelling'
    path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='substituída'):
        submit_run(run)
    with pytest.raises(RuntimeError, match='substituída'):
        merge_run(run)
    new_run = prepare_run(project, selected_ids=manifest['selected_ids'])
    assert new_run != run
