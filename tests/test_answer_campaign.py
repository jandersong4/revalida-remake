import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from src.answer_batch import teacher_question_path
from src.answer_campaign import (
    HALF_VERSIONS, VERSIONS, all_terminal, consolidate_campaign, prepare_campaign,
    prepare_campaign_retries, refresh_campaign, submit_campaign,
)


class FakeBatchAPI:
    api_key = 'test'
    client = None

    def __init__(self):
        self.uploads = {}
        self.remotes = {}
        self.creations = 0
        self.phase = 'in_progress'
        self.fail_shift_one = True

    def upload_batch_input_file(self, path):
        name = Path(path).parent.name
        self.uploads[name] = Path(path)
        return SimpleNamespace(id=f'file_{name}')

    def create_batch(self, uploaded, **_):
        self.creations += 1
        run_id = uploaded.id.removeprefix('file_')
        remote = self._remote(f'batch_{run_id}', uploaded.id)
        self.remotes[remote.id] = remote
        return remote

    def _remote(self, batch_id, input_file_id):
        return SimpleNamespace(id=batch_id, input_file_id=input_file_id,
                               endpoint='/v1/chat/completions', status=self.phase,
                               output_file_id='out_' + batch_id,
                               error_file_id=None, request_counts={
                                   'total': 85, 'completed': 85, 'failed': 0}, errors=[])

    def check_batch_status(self, batch_id, **_):
        remote = self.remotes[batch_id]
        remote.status = self.phase
        return remote

    def download_batch_files(self, batch_id, output_path, error_path):
        remote = self.remotes[batch_id]
        run_id = batch_id.removeprefix('batch_')
        requests = [json.loads(line) for line in self.uploads[run_id].read_text().splitlines()]
        version = json.loads((self.uploads[run_id].parent / 'manifest.json').read_text())['version']
        rows = []
        for index, request in enumerate(requests):
            if self.fail_shift_one and version == 'shift1' and index == 0 and len(requests) == 85:
                continue
            rows.append({'custom_id': request['custom_id'], 'error': None,
                         'response': {'status_code': 200, 'body': {'model': 'gpt-4.1',
                         'choices': [{'finish_reason': 'stop', 'message': {
                             'content': json.dumps({'answer': 'A', 'justification': 'Teste.'}),
                             'refusal': None}}]}}})
        Path(output_path).write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        return remote


class AnswerCampaignTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for _, filename in VERSIONS:
            target = teacher_question_path(self.root, filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(teacher_question_path(Path.cwd(), filename), target)
        self.api = FakeBatchAPI()

    def test_five_batches_resume_monitor_merge_and_selective_retry(self):
        path = prepare_campaign(self.root, model='gpt-4.1')
        registry = json.loads(path.read_text())
        self.assertEqual(list(registry['versions']), [v for v, _ in VERSIONS])
        self.assertEqual([len(e['runs']) for e in registry['versions'].values()], [1] * 5)
        with patch('src.answer_batch._api', return_value=self.api):
            submit_campaign(path)
            self.assertEqual(self.api.creations, 5)
            submit_campaign(path)
            self.assertEqual(self.api.creations, 5)
            with patch.object(self.api, 'check_batch_status', side_effect=ConnectionError('temporário')):
                with self.assertRaisesRegex(ConnectionError, 'temporário'):
                    refresh_campaign(path)
            saved = json.loads(path.read_text())
            self.assertIn('ConnectionError', saved['versions']['original']['runs'][0]['last_check_error'])
            first = refresh_campaign(path)
            self.assertFalse(all_terminal(first))
            self.assertNotIn('last_check_error', first['versions']['original']['runs'][0])
            self.api.phase = 'completed'
            done = refresh_campaign(path)
            self.assertTrue(all_terminal(done))
            merged = consolidate_campaign(path)
            self.assertEqual([e['runs'][-1]['batch_id'] for e in merged['versions'].values()],
                             [e['runs'][-1]['batch_id'] for e in done['versions'].values()])
            self.assertEqual(merged['versions']['shift1']['runs'][-1]['failed_count'], 1)
            for version, entry in merged['versions'].items():
                result = pd.read_excel(entry['output_path'], sheet_name='Questions')
                self.assertEqual(len(result), 85)
                self.assertTrue(result['question ID'].notna().all())
                self.assertEqual(result['correct_answer'].notna().sum(), 85)
                self.assertEqual(result['answer'].notna().sum(), 84 if version == 'shift1' else 85)
            retries = prepare_campaign_retries(path)
            self.assertEqual([len(e['runs']) for e in retries['versions'].values()], [1, 1, 2, 1, 1])
            self.assertEqual(retries['versions']['shift1']['runs'][-1]['request_count'], 1)
            submit_campaign(path)
            self.assertEqual(self.api.creations, 6)
            refresh_campaign(path)
            consolidate_campaign(path)
        final = pd.read_excel(json.loads(path.read_text())['versions']['shift1']['output_path'])
        self.assertEqual(final['answer'].notna().sum(), 85)

    def test_mislabelled_version_blocks_before_paid_submission(self):
        path = prepare_campaign(self.root, model='gpt-4.1')
        registry = json.loads(path.read_text())
        registry['versions']['shift1']['runs'][0]['run_dir'] = registry['versions']['original']['runs'][0]['run_dir']
        path.write_text(json.dumps(registry))
        with patch('src.answer_batch._api', return_value=self.api):
            with self.assertRaisesRegex(RuntimeError, 'manifesto não corresponde'):
                submit_campaign(path)
        self.assertEqual(self.api.creations, 0)

    def test_existing_result_blocks_new_campaign(self):
        destination = self.root / 'data/results/2025/gpt-4.1/gpt-4.1_original.xlsx'
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'historical result')
        with self.assertRaisesRegex(RuntimeError, 'Resultado já existe'):
            prepare_campaign(self.root, model='gpt-4.1')
        self.assertFalse((destination.parent / 'batches.json').exists())

    def test_half_pair_uses_separate_registry_and_original_gold(self):
        for _, filename in HALF_VERSIONS:
            target = teacher_question_path(self.root, filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(teacher_question_path(Path.cwd(), filename), target)
        path = prepare_campaign(self.root, model='gpt-4.1',
                                versions=('half_1', 'half_2'))
        self.assertEqual(path.name, 'batches__half.json')
        registry = json.loads(path.read_text())
        self.assertEqual(list(registry['versions']), ['half_1', 'half_2'])
        self.assertEqual([entry['row_count'] for entry in registry['versions'].values()], [85, 85])
        self.assertEqual(prepare_campaign(self.root, model='gpt-4.1',
                                          versions=('half_1', 'half_2')), path)
        with patch('src.answer_batch._api', return_value=self.api):
            submit_campaign(path)
            self.api.phase = 'completed'
            refresh_campaign(path)
            consolidate_campaign(path)
        for version, entry in registry['versions'].items():
            output = pd.read_excel(entry['output_path'], sheet_name='Questions')
            source = pd.read_excel(entry['input_path'], sheet_name='Questions')
            self.assertEqual(output['correct_answer'].tolist(), source['correct_answer'].tolist())
            self.assertEqual(output['question ID'].tolist(), source['question ID'].tolist())
            self.assertEqual(output['answer'].tolist(), ['A'] * 85)
            self.assertEqual(len(output), 85)


if __name__ == '__main__':
    unittest.main()
