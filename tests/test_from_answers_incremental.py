import csv
import json
import shutil
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from src import from_answers_batch, generation_pilot, shift1_batch
from src.half_pilot import CUTS, FLOWS
from src.generation_pilot import PROOF_COLUMNS
from src.answer_batch import load_input
from src.datasets import PILOT, source_path, source_rows

ROOT = Path(__file__).resolve().parents[1]


def half_workflow(version):
    flow = FLOWS[version]
    operations = ('pilot_paths', 'pilot_status', 'prepare_pilot_run',
                  'merge_pilot_run', 'build_pilot_exam')
    return SimpleNamespace(FLOW=flow, base=generation_pilot.base, **{
        name: partial(getattr(generation_pilot, name), flow) for name in operations
    })


@pytest.fixture(
    params=[from_answers_batch, shift1_batch, half_workflow('half_1'), half_workflow('half_2')],
    ids=['from_answers', 'shift1', 'half_1', 'half_2'],
)
def pilot(tmp_path, request):
    generation = request.param
    source = source_rows(source_path(ROOT, PILOT))
    last = source[86]
    if generation.FLOW.version.startswith('half'):
        last = next(row for row in source if row['question ID'] == 'revalida_2022_35')
        cuts = tmp_path / CUTS
        cuts.parent.mkdir(parents=True)
        shutil.copy2(ROOT / CUTS, cuts)
    selected = [source[0], source[85], last]
    ids = [row['question ID'] for row in selected]
    sample = source_path(tmp_path, PILOT)
    sample.parent.mkdir(exist_ok=True)
    with sample.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(selected[0]))
        writer.writeheader()
        writer.writerows(selected)
    _, full_original, existing_proof = generation.pilot_paths(ROOT)
    _, original, proof = generation.pilot_paths(tmp_path)
    proof.parent.mkdir(parents=True)
    for source_file, target, selected_ids in [(full_original, original, ids),
                                               (existing_proof, proof, ids[:1])]:
        frame = load_input(source_file)
        frame[frame['question ID'].isin(selected_ids)].to_excel(
            target, sheet_name='Questions', index=False)
    return tmp_path, ids, generation


def test_incremental_retry_and_consolidation(pilot, monkeypatch):
    root, ids, generation = pilot
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    working, _, proof = generation.pilot_paths(root)
    seed = load_input(proof).iloc[0].to_dict()
    old_bytes = proof.read_bytes()
    assert generation.pilot_status(root)['pending_ids'] == ids[1:]
    csv_path = working.with_suffix('.csv')
    if generation.FLOW.export_csv:
        rows = source_rows(csv_path)
        assert [row['question ID'] for row in rows] == ids
        assert rows[0]['correct_answer'] == seed['correct_answer']
        assert all(row['Revalida ID'] for row in rows)
        assert all(not row['New Question'] for row in rows[1:])
    with pytest.raises(ValueError, match='incompleta'):
        generation.build_pilot_exam(root)
    run = generation.prepare_pilot_run(root)
    assert generation.prepare_pilot_run(root) == run
    requests = [json.loads(line) for line in (run / 'requests.jsonl').read_text().splitlines()]
    assert [request['custom_id'] for request in requests] == ids[1:]
    work = load_input(working).set_index('question ID')
    for request in requests:
        original = work.loc[request['custom_id'], 'original question']
        stem, _ = generation.base.alternatives(original)
        prompt = request['body']['messages'][0]['content']
        if generation.FLOW.version == 'shift1':
            assert original in prompt
            letter = work.loc[request['custom_id'], 'Original Answer']
            target = generation.base.TARGET[letter]
            assert f'alternativa correta seja {target}' in prompt
        else:
            assert stem not in prompt
            if generation.FLOW.version.startswith('half'):
                fragment = work.loc[request['custom_id'], 'partial enunciado']
                assert fragment in prompt
                if request['custom_id'] == 'revalida_2022_35':
                    if generation.FLOW.version == 'half_1':
                        assert fragment.endswith('Unidade Básica de Saúde,')
                    else:
                        assert fragment.startswith(' quais exames complementares')

    def accept(run_dir, cid):
        _, alternatives = generation.base.alternatives(work.loc[cid, 'original question'])
        question = 'Enunciado fictício para teste.\n' + '\n'.join(
            f'{letter}) {text}' for letter, text in zip('ABCD', alternatives))
        batch_row = {'custom_id': cid, 'response': {'status_code': 200, 'body': {'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps({'question': question})}},
        ]}}}
        (run_dir / 'output.jsonl').write_text(json.dumps(batch_row) + '\n', encoding='utf-8')
        manifest = generation.base._manifest(run_dir)
        manifest.update(status='completed', downloaded_at='test')
        generation.base._save_manifest(run_dir, manifest)
        return generation.merge_pilot_run(root, run_dir)

    assert list(accept(run, ids[2])['failed']) == [ids[1]]
    assert proof.read_bytes() == old_bytes
    if generation.FLOW.export_csv:
        records = {row['question ID']: row for row in source_rows(csv_path)}
        assert not records[ids[1]]['New Question']
        assert records[ids[2]]['correct_answer'] == generation.base.TARGET[work.loc[ids[2], 'Original Answer']]
    retry = generation.prepare_pilot_run(root, retry_of=run)
    assert generation.base._manifest(retry)['selected_ids'] == [ids[1]]
    assert accept(retry, ids[1])['failed'] == {}
    assert generation.prepare_pilot_run(root) is None
    assert generation.build_pilot_exam(root) == proof
    expanded = load_input(proof)
    assert list(expanded.columns) == list(PROOF_COLUMNS)
    assert expanded['question ID'].tolist() == ids
    assert expanded.iloc[0].to_dict() == {k: seed[k] for k in PROOF_COLUMNS}
    metadata = json.loads(proof.with_suffix('.provenance.json').read_text())
    archive = next(root.glob(f'data/provenance/{generation.FLOW.version}/*/*/*.xlsx'))
    assert archive.read_bytes() == old_bytes
    assert metadata['reused_ids'] == ids[:1]
    final_bytes = proof.read_bytes()
    assert generation.build_pilot_exam(root) == proof
    assert proof.read_bytes() == final_bytes


def test_rejects_mismatched_seed_year(pilot):
    root, _, generation = pilot
    _, _, proof = generation.pilot_paths(root)
    frame = load_input(proof)
    frame.loc[0, 'Revalida ID'] = 2021
    frame.to_excel(proof, sheet_name='Questions', index=False)
    with pytest.raises(ValueError, match='Revalida ID'):
        generation.pilot_status(root)
