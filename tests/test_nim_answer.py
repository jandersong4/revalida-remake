import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from src.answer_batch import teacher_question_path
from src.answer_campaign import HALF_VERSIONS, VERSIONS
from src.llm_calls import NvidiaNIMLLM
from src.nim_answer import (consolidate_ready, parse_response, prepare_campaign,
                            report, run_pass)


class FakeNIM:
    api_key = 'fake-key'

    def __init__(self):
        self.calls = []
        self.fail_second_once = True

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_second_once and len(self.calls) == 2:
            self.fail_second_once = False
            raise ConnectionError('conexão perdida')
        return SimpleNamespace(
            id=f'response-{len(self.calls)}', model=kwargs['model'],
            choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
                content=json.dumps({'answer': 'E' if 'original_e' in kwargs['prompt'] else 'A',
                                    'justification': 'Resposta de teste.'}), refusal=None))])


class NIMAnswerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for _, filename in VERSIONS:
            target = teacher_question_path(self.root, filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(teacher_question_path(Path.cwd(), filename), target)

    def test_parse_rejects_wrong_schema_and_letter(self):
        self.assertEqual(parse_response('{"answer":"A","justification":"ok"}',
                                        version='original', finish_reason='stop'), ('A', 'ok'))
        with self.assertRaises(ValueError):
            parse_response('{"answer":"E","justification":"ok"}',
                           version='original', finish_reason='stop')
        with self.assertRaises(ValueError):
            parse_response('{"answer":"A","justification":"ok","extra":1}',
                           version='original', finish_reason='stop')
        with self.assertRaises(ValueError):
            parse_response('{"answer":"A","justification":"ok"}',
                           version='original', finish_reason='length')

    def test_half_pair_prepares_separately_and_routes_first_prompt(self):
        for _, filename in HALF_VERSIONS:
            target = teacher_question_path(self.root, filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(teacher_question_path(Path.cwd(), filename), target)
        path = prepare_campaign(self.root, model='nvidia/test-half',
                                replicate_id='pilot', versions=('half_1', 'half_2'))
        self.assertEqual(path.name, 'nim_campaign__half__pilot.json')
        state = report(path)
        self.assertEqual(list(state), ['half_1', 'half_2'])
        self.assertEqual(Path(state['half_1']['output_path']).name, 'test-half_half_1.xlsx')
        with self.assertRaisesRegex(RuntimeError, 'Já existe campanha NIM'):
            prepare_campaign(self.root, model='nvidia/test-half',
                             replicate_id='another-pilot', versions=('half_1', 'half_2'))
        api = FakeNIM()
        state = run_pass(path, client=api, max_items=1)
        self.assertEqual(state['half_1']['accepted'], 1)
        self.assertEqual(state['half_2']['accepted'], 0)
        source = pd.read_excel(teacher_question_path(self.root, 'gpt-4.1_half_1.xlsx'),
                               sheet_name='Questions')
        self.assertEqual(api.calls[0]['prompt'], source.loc[0, 'prompt'])
        self.assertNotIn(source.loc[0, 'correct_answer'], api.calls[0].keys())

    def test_client_sends_literal_prompt_and_json_schema(self):
        sent = []
        fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: sent.append(kwargs) or SimpleNamespace(choices=[]))))
        api = NvidiaNIMLLM(api_key='fake', client=fake)
        prompt = 'Questão exata\nA) Um\nB) Dois'
        schema = {'type': 'json_schema', 'json_schema': {'name': 'test', 'schema': {}}}
        api.create_chat_completion(model='openai/gpt-oss-20b', prompt=prompt,
                                   response_format=schema, temperature=0, max_tokens=512,
                                   enable_thinking=False)
        self.assertEqual(sent[0]['messages'], [{'role': 'user', 'content': prompt}])
        self.assertEqual(sent[0]['response_format'], schema)
        self.assertEqual(sent[0]['model'], 'openai/gpt-oss-20b')
        self.assertEqual(sent[0]['extra_body'],
                         {'chat_template_kwargs': {'enable_thinking': False}})
        with self.assertRaises(NotImplementedError):
            api.send_batch_api_request()

    def test_resume_errors_and_all_five_outputs(self):
        path = prepare_campaign(self.root, model='stg/nvidia/test-e4b', replicate_id='unit')
        api = FakeNIM()
        first = run_pass(path, client=api, max_items=3)
        self.assertEqual(Path(first['original']['output_path']).name, 'test-e4b_original.xlsx')
        self.assertEqual(first['original']['accepted'], 2)
        self.assertEqual(len(first['original']['pending']), 83)
        self.assertFalse(Path(first['original']['output_path']).exists())
        self.assertEqual(len(api.calls), 3)
        self.assertEqual(api.calls[0]['response_format']['type'], 'json_schema')
        second = run_pass(path, client=api)
        self.assertEqual(len(api.calls), 426)
        self.assertEqual([second[v]['accepted'] for v, _ in VERSIONS], [85] * 5)
        for version, _ in VERSIONS:
            output = Path(second[version]['output_path'])
            frame = pd.read_excel(output, sheet_name='Questions', dtype={'question ID': str})
            source = pd.read_excel(teacher_question_path(self.root, dict(VERSIONS)[version]),
                                   sheet_name='Questions', dtype={'question ID': str})
            self.assertEqual(frame['question ID'].tolist(), source['question ID'].tolist())
            self.assertEqual(frame['Revalida ID'].tolist(), source['Revalida ID'].tolist())
            self.assertEqual(frame['correct_answer'].tolist(), source['correct_answer'].tolist())
            self.assertTrue(frame['answer'].notna().all())
            self.assertEqual(frame['Version'].tolist(), [version] * len(source))
            self.assertEqual(list(frame.columns),
                             [name for name in source.columns if name != 'categoria']
                             + ['answer', 'justification', 'Version', 'categoria'])
            self.assertEqual(frame['categoria'].tolist(), source['categoria'].tolist())
        consolidate_ready(path)
        run_pass(path, client=api)
        self.assertEqual(len(api.calls), 426)

    def test_registry_tamper_blocks_calls(self):
        path = prepare_campaign(self.root, model='stg/nvidia/test-e4b', replicate_id='tamper')
        registry = json.loads(path.read_text())
        registry['versions']['shift1']['input_sha256'] = 'bad'
        path.write_text(json.dumps(registry))
        api = FakeNIM()
        with self.assertRaises(RuntimeError):
            run_pass(path, client=api)
        self.assertEqual(api.calls, [])

    def test_concurrency_is_bounded_and_resume_keeps_ids(self):
        class ConcurrentNIM:
            api_key = 'fake-key'

            def __init__(self):
                self.lock = threading.Lock()
                self.active = self.peak = 0
                self.calls = []

            def create_chat_completion(self, **kwargs):
                with self.lock:
                    self.active += 1
                    self.peak = max(self.peak, self.active)
                    self.calls.append(kwargs)
                time.sleep(0.02)
                with self.lock:
                    self.active -= 1
                return SimpleNamespace(
                    id='test', model=kwargs['model'],
                    choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
                        content='{"answer":"A","justification":"Teste."}', refusal=None))])

        path = prepare_campaign(self.root, model='nvidia/test-parallel',
                                replicate_id='parallel', enable_thinking=False,
                                max_workers=3, max_tokens=1024)
        api = ConcurrentNIM()
        first = run_pass(path, client=api, max_items=7)
        self.assertEqual(api.peak, 3)
        self.assertEqual(len(api.calls), 7)
        self.assertTrue(all(call['enable_thinking'] is False for call in api.calls))
        self.assertEqual(first['original']['accepted'], 7)
        self.assertEqual(first['original_e']['accepted'], 0)
        second = run_pass(path, client=api, max_items=3)
        self.assertEqual(second['original']['accepted'], 10)
        self.assertEqual(len(api.calls), 10)
        with self.assertRaises(RuntimeError):
            prepare_campaign(self.root, model='nvidia/test-parallel',
                             replicate_id='parallel', enable_thinking=True,
                             max_workers=3, max_tokens=1024)

    def test_lightning_requires_explicit_thinking_mode(self):
        model = 'nvidia/nemotron-3.5-lightning-30b-a3b'
        with self.assertRaisesRegex(ValueError, 'enable_thinking explícito'):
            prepare_campaign(self.root, model=model, replicate_id='missing-mode')
        path = prepare_campaign(self.root, model=model, replicate_id='direct',
                                enable_thinking=False, max_workers=3)
        self.assertEqual(len(report(path)), 5)
        registry = json.loads(path.read_text())
        registry['config']['enable_thinking'] = None
        path.write_text(json.dumps(registry))
        api = FakeNIM()
        with self.assertRaisesRegex(ValueError, 'enable_thinking explícito'):
            run_pass(path, client=api, max_items=1)
        self.assertEqual(api.calls, [])

    def test_repeated_truncation_stops_campaign(self):
        class TruncatedNIM:
            api_key = 'fake-key'

            def __init__(self):
                self.calls = []

            def create_chat_completion(self, **kwargs):
                self.calls.append(kwargs)
                return SimpleNamespace(
                    id='truncated', model=kwargs['model'],
                    choices=[SimpleNamespace(finish_reason='length', message=SimpleNamespace(
                        content=None, refusal=None))])

        path = prepare_campaign(self.root, model='nvidia/test-truncation',
                                replicate_id='cutoff', max_workers=1)
        api = TruncatedNIM()
        with self.assertRaisesRegex(RuntimeError, 'três respostas consecutivas'):
            run_pass(path, client=api)
        self.assertEqual(len(api.calls), 3)
        self.assertEqual(report(path)['original']['accepted'], 0)


if __name__ == '__main__':
    unittest.main()
