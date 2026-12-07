import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from src import answer_batch, answer_campaign, nim_answer
from src.datasets import PILOT, source_path
from test_answer_campaign import FakeBatchAPI
from test_nim_answer import FakeNIM

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pilot(tmp_path):
    source_path(tmp_path, PILOT).parent.mkdir()
    shutil.copy2(source_path(ROOT, PILOT), source_path(tmp_path, PILOT))
    for _, filename in answer_campaign.PILOT_VERSIONS:
        target = answer_batch.teacher_question_path(tmp_path, filename, dataset=PILOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(answer_batch.teacher_question_path(ROOT, filename, dataset=PILOT), target)
    return tmp_path


def test_batch_pilot_simulates_both_versions_and_blocks_existing_result(pilot, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'fake')
    campaign = answer_campaign.prepare_campaign(pilot, model='gpt-4.1')
    registry = json.loads(campaign.read_text())
    assert registry['dataset'] == PILOT and registry['year'] is None
    assert [entry['row_count'] for entry in registry['versions'].values()] == [432, 432]
    api = FakeBatchAPI()
    api.phase = 'completed'
    monkeypatch.setattr(answer_batch, '_api', lambda _: api)
    answer_campaign.submit_campaign(campaign)
    answer_campaign.refresh_campaign(campaign)
    answer_campaign.consolidate_campaign(campaign)
    for version, entry in registry['versions'].items():
        df = pd.read_excel(entry['output_path'])
        assert list(df.columns) == [*answer_batch.REQUIRED, 'answer', 'justification', 'Version']
        assert df['Version'].tolist() == [version] * 432
        assert df['answer'].tolist() == ['A'] * 432
    with pytest.raises(RuntimeError, match='Resultado já existe'):
        answer_campaign.prepare_campaign(pilot, model='gpt-4.1', replicate_id='another')


def test_nim_pilot_simulates_both_versions_and_blocks_collisions(pilot):
    model = 'nvidia/test-pilot'
    campaign = nim_answer.prepare_campaign(pilot, model=model)
    api = FakeNIM()
    api.fail_second_once = False
    state = nim_answer.run_pass(campaign, client=api)
    assert len(api.calls) == 864
    for version, entry in state.items():
        assert entry['accepted'] == entry['total'] == 432
        output = Path(entry['output_path'])
        assert output.parent.parent.name == PILOT
        assert output.name == f'test-pilot_{version}.xlsx'
        assert pd.read_excel(output)['Version'].tolist() == [version] * 432
    with pytest.raises(RuntimeError, match='Já existe campanha NIM'):
        nim_answer.prepare_campaign(pilot, model=model, replicate_id='another')
    with pytest.raises(ValueError, match='Colisão'):
        nim_answer.prepare_campaign(pilot, model='other/test-pilot')


@pytest.mark.parametrize('rows', [slice(1, None), slice(None, None, -1)])
def test_pilot_rejects_incomplete_or_reordered_versions(pilot, rows):
    path = answer_batch.teacher_question_path(pilot, 'original question_E.xlsx', dataset=PILOT)
    frame = pd.read_excel(path)
    frame.iloc[rows].to_excel(path, sheet_name='Questions', index=False)
    with pytest.raises(ValueError, match='IDs ou ordem'):
        answer_campaign.validate_teacher_campaign(pilot)
    with pytest.raises(FileNotFoundError):
        answer_campaign.validate_teacher_campaign(pilot, versions=('half_1', 'half_2'))


@pytest.mark.parametrize('provider', ['batch', 'nim'])
def test_incremental_imports_history_and_collects_only_added_ids(pilot, monkeypatch, provider):
    from src import answer_reuse
    from src.model_paths import claim_model_folder

    model = 'gpt-4.1' if provider == 'batch' else 'nvidia/test-pilot'
    full_id = f'openai/{model}' if provider == 'batch' else model

    def resize(count):
        sample = pd.read_csv(source_path(ROOT, PILOT), dtype=str, keep_default_na=False)
        sample.iloc[:count].to_csv(source_path(pilot, PILOT), index=False)
        for _, filename in answer_campaign.PILOT_VERSIONS:
            frame = answer_batch.load_input(answer_batch.teacher_question_path(ROOT, filename, dataset=PILOT))
            path = answer_batch.teacher_question_path(pilot, filename, dataset=PILOT)
            frame.iloc[:count].to_excel(path, sheet_name='Questions', index=False)

    def run_batch():
        path = answer_campaign.prepare_campaign(pilot, model=model, incremental=True)
        registry = json.loads(path.read_text())
        assert all(len(v['request_ids']) == 1 for v in registry['versions'].values())
        answer_campaign.submit_campaign(path)
        answer_campaign.refresh_campaign(path)
        answer_campaign.consolidate_campaign(path)
        return path

    def run_nim():
        path = nim_answer.prepare_campaign(pilot, model=model, incremental=True)
        assert all(len(state['pending']) == 1 for state in nim_answer.report(path).values())
        client = FakeNIM()
        client.fail_second_once = False
        nim_answer.run_pass(path, client=client)
        assert len(client.calls) == 2
        return path

    resize(2)
    hist_entries = {}
    for version, filename in answer_campaign.PILOT_VERSIONS:
        frame = answer_batch.load_input(answer_batch.teacher_question_path(pilot, filename, dataset=PILOT)).iloc[:1]
        old = answer_batch._result_path(pilot, '2025', model, version)
        claim_model_folder(old.parent, full_id)
        answer_reuse.write_result(old, answer_reuse.output_frame(
            frame, version, {frame.iloc[0]['question ID']: ['B', 'Resposta histórica.']}))
        hist_entries[version] = {'output_path': str(old)}
    if provider == 'nim':
        config = nim_answer._config(model=model, base_url='https://integrate.api.nvidia.com/v1',
                                    replicate_id=None, temperature=0, max_tokens=512, seed=None,
                                    max_attempts=4, enable_thinking=None, max_workers=1)
        (old.parent / 'nim_campaign.json').write_text(json.dumps(
            {'model': model, 'versions': hist_entries, 'config': config}))
        run = run_nim
    else:
        monkeypatch.setenv('OPENAI_API_KEY', 'fake')
        client = FakeBatchAPI()
        client.phase = 'completed'
        monkeypatch.setattr(answer_batch, '_api', lambda _: client)
        run = run_batch

    first = run()
    resize(3)
    assert run() == first
    for version, _ in answer_campaign.PILOT_VERSIONS:
        destination = answer_batch._result_path(pilot, PILOT, model, version)
        result = pd.read_excel(destination)
        assert result['answer'].tolist() == ['B', 'A', 'A']
        assert result['justification'].iloc[0] == 'Resposta histórica.'
        assert len(pd.read_excel(hist_entries[version]['output_path'])) == 1


@pytest.fixture
def new_original(pilot):
    original = pd.read_excel(answer_batch.teacher_question_path(
        pilot, 'original question.xlsx', dataset=PILOT))
    frame = original.copy()
    frame['question'] = [answer_batch.new_original_question(q, a)
                         for q, a in zip(frame['question'], frame['correct_answer'])]
    frame['prompt'] = [answer_batch.E_PROMPT_PREFIX + q + answer_campaign.AD_PROMPT_SUFFIX
                       for q in frame['question']]
    target = answer_batch.teacher_question_path(pilot, 'new_original.xlsx', dataset=PILOT)
    frame.to_excel(target, sheet_name='Questions', index=False)
    return pilot, target, frame


@pytest.mark.parametrize('backend', ['batch', 'nim'])
def test_new_original_campaign_roundtrip(new_original, monkeypatch, backend):
    root, target, frame = new_original
    assert target.parent == root / 'data/Teacher Questions'
    selection = ('new_original',)
    if backend == 'batch':
        monkeypatch.setenv('OPENAI_API_KEY', 'fake')
        path = answer_campaign.prepare_campaign(root, model='gpt-4.1', versions=selection)
        api = FakeBatchAPI()
        api.phase = 'completed'
        monkeypatch.setattr(answer_batch, '_api', lambda _: api)
        answer_campaign.submit_campaign(path)
        answer_campaign.refresh_campaign(path)
        answer_campaign.consolidate_campaign(path)
        result = root / 'data/results/sample_questions/gpt-4.1/gpt-4.1_new_original.xlsx'
    else:
        path = nim_answer.prepare_campaign(root, model='nvidia/test-pilot', versions=selection)
        api = FakeNIM()
        api.fail_second_once = False
        nim_answer.run_pass(path, client=api)
        result = root / 'data/results/sample_questions/test-pilot/test-pilot_new_original.xlsx'
    saved = pd.read_excel(result)
    assert saved['Version'].tolist() == ['new_original'] * 432
    assert saved['model'].tolist() == ['original'] * 432
    assert saved['correct_answer'].tolist() == frame['correct_answer'].tolist()
    assert list(saved.columns) == [*answer_batch.REQUIRED, 'answer', 'justification', 'Version']


def test_new_original_rejects_changed_stem(new_original):
    root, target, frame = new_original
    frame.loc[0, 'question'] = 'Texto modificado.\n' + frame.loc[0, 'question']
    frame.loc[0, 'prompt'] = answer_batch.E_PROMPT_PREFIX + frame.loc[0, 'question'] + answer_campaign.AD_PROMPT_SUFFIX
    frame.to_excel(target, sheet_name='Questions', index=False)
    with pytest.raises(ValueError, match='transformação da original'):
        answer_campaign.validate_teacher_campaign(root, versions=('new_original',), dataset=PILOT)


def test_new_original_selection_is_explicit_and_campaign_paths_are_distinct(pilot):
    assert 'new_original' not in dict(answer_campaign._selected(None, PILOT))
    combined = tuple(v for v, _ in answer_campaign.ALL_VERSIONS) + ('new_original',)
    assert len(answer_campaign._selected(combined, PILOT)) == 8
    for module, kwargs in [(answer_campaign, {'model': 'gpt-4.1'}),
                           (nim_answer, {'model': 'nvidia/test-pilot'})]:
        assert module.campaign_path(pilot, versions=('new_original',), **kwargs) != module.campaign_path(pilot, **kwargs)
    with pytest.raises(ValueError, match='sample_questions'):
        answer_campaign._selected(('new_original',), '2025')


@pytest.mark.parametrize('letter', list('ABCD'))
def test_new_original_multiline_alternative(letter):
    question = 'Enunciado.\n\n' + '\n'.join(f'{a}) texto {a}\ncontinuação {a}' for a in 'ABCD')
    transformed = answer_batch.new_original_question(question, letter)
    assert f'{letter}) {answer_batch.NEW_ORIGINAL_OPTION}' in transformed
    assert f'continuação {letter}' not in transformed
    for other in set('ABCD') - {letter}:
        assert f'{other}) texto {other}\ncontinuação {other}' in transformed


@pytest.mark.parametrize('backend', ['batch', 'nim'])
def test_auto_discovery_adds_version_and_collects_only_missing(new_original, monkeypatch, backend):
    root, target, frame = new_original
    sample = pd.read_csv(source_path(root, PILOT), dtype=str, keep_default_na=False)
    sample.iloc[:2].to_csv(source_path(root, PILOT), index=False)
    for filename in ['original question.xlsx', 'original question_E.xlsx']:
        path = answer_batch.teacher_question_path(root, filename, dataset=PILOT)
        df = answer_batch.load_input(path).iloc[:2]
        df.to_excel(path, sheet_name='Questions', index=False)
    target.unlink()
    assert answer_campaign.discover_versions(root) == ('original', 'original_e')
    if backend == 'batch':
        monkeypatch.setenv('OPENAI_API_KEY', 'fake')
        api = FakeBatchAPI()
        api.phase = 'completed'
        monkeypatch.setattr(answer_batch, '_api', lambda _: api)
        def run():
            path = answer_campaign.prepare_campaign(root, model='gpt-4.1', incremental=True,
                versions=answer_campaign.discover_versions(root))
            state = json.loads(path.read_text())
            pending = {v: len(e['request_ids']) for v, e in state['versions'].items()}
            answer_campaign.submit_campaign(path)
            answer_campaign.refresh_campaign(path)
            answer_campaign.consolidate_campaign(path)
            return pending
    else:
        api = FakeNIM()
        api.fail_second_once = False
        def run():
            path = nim_answer.prepare_campaign(root, model='nvidia/test-pilot', incremental=True,
                versions=answer_campaign.discover_versions(root))
            pending = {v: len(e['pending']) for v, e in nim_answer.report(path).items()}
            nim_answer.run_pass(path, client=api)
            return pending
    assert run() == {'original': 2, 'original_e': 2}
    frame.iloc[:2].to_excel(target, sheet_name='Questions', index=False)
    assert answer_campaign.discover_versions(root) == ('original', 'original_e', 'new_original')
    assert run() == {'original': 0, 'original_e': 0, 'new_original': 2}
    # Uma retomada preserva a seleção e não duplica chamadas já aceitas.
    if backend == 'nim':
        calls = len(api.calls)
        assert run() == {'original': 0, 'original_e': 0, 'new_original': 0}
        assert len(api.calls) == calls
    else:
        creations = api.creations
        run()
        assert api.creations == creations


def test_local_notebook_extends_manifest_without_reopening_completed_versions(tmp_path):
    notebook = json.loads((ROOT / 'Answer Questions Local.ipynb').read_text())
    namespace = {"Path": Path, "json": json}
    for cell in notebook['cells']:
        code = ''.join(cell['source'])
        if cell['cell_type'] == 'code' and ('VERSIONS = (' in code or 'def get_manifest(' in code):
            exec(compile(code, 'local-notebook', 'exec'), namespace)
    folder = tmp_path / 'model'
    folder.mkdir()
    config = {'model': 'org/model'}
    inputs = {'original': {'sha256': 'old'}}
    manifest = namespace['get_manifest'](folder, config, inputs)
    manifest['versions']['original']['closed'] = True
    namespace['write_json'](folder / 'local_campaign.json', manifest)
    extended = {**inputs, 'new_original': {'sha256': 'new'}}
    result = namespace['get_manifest'](folder, config, extended)
    assert result['versions']['original']['closed'] is True
    assert result['versions']['new_original']['closed'] is False
    assert len(list(folder.glob('local_campaign_previous_*.json'))) == 1
    assert namespace['get_manifest'](folder, config, extended) == result
    with pytest.raises(ValueError, match='diverge'):
        namespace['get_manifest'](folder, config, {**extended, 'original': {'sha256': 'changed'}})
