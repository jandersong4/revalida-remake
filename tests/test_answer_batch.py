import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from src.answer_batch import (
    ANSWER_SCHEMA, ANSWER_SCHEMA_E, TEMPERATURE, batch_id, build_e_prompt,
    download_run, load_input, merge_run,
    prepare_retry, prepare_run, resume_run, status_run, submit_run, validate_input,
    validate_model, teacher_question_path, resolve_input_path,
)
from src.llm_calls import MaritacaLLM


def response(cid, content=None, *, status=200, finish='stop', refusal=None, model='gpt-4.1'):
    return {'custom_id': cid, 'response': {'status_code': status, 'body': {
        'model': model, 'choices': [{'finish_reason': finish, 'message': {
            'content': content, 'refusal': refusal}}]}}, 'error': None}


class AnswerBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        source = self.root / 'data' / 'Teacher Questions' / '2025'
        source.mkdir(parents=True)
        self.source = source / 'sample.xlsx'
        questions = ['Enunciado um\nA) A\nB) B\nC) C\nD) D',
                     'Enunciado dois\nA) A\nB) B\nC) C\nD) D',
                     'Enunciado três\nA) A\nB) B\nC) C\nD) D']
        self.df = pd.DataFrame({
            'question ID': ['one', 'two', 'three'], 'Revalida ID': [2025] * 3,
            'question': questions, 'correct_answer': ['A', 'B', 'C'],
            'prompt': [f'Responda: {q}' for q in questions], 'model': ['original'] * 3,
        })
        self.df.to_excel(self.source, sheet_name='Questions', index=False)

    def complete(self, run, output, errors=(), status='completed'):
        for name, records in [('output.jsonl', output), ('errors.jsonl', errors)]:
            (run / name).write_text(''.join(json.dumps(x) + '\n' for x in records), encoding='utf-8')
        manifest_path = run / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['status'] = status
        manifest['downloaded_at'] = 'simulated'
        for name in ('output.jsonl', 'errors.jsonl'):
            manifest[name + '_sha256'] = hashlib.sha256((run / name).read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    def test_jsonl_merge_retry_and_source_integrity(self):
        before = self.source.read_bytes()
        run = prepare_run(self.source, project_root=self.root)
        lines = [json.loads(x) for x in (run / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([x['custom_id'] for x in lines], ['one', 'two', 'three'])
        for row, item in zip(self.df.itertuples(index=False), lines):
            body = item['body']
            self.assertEqual(body['messages'], [{'role': 'user', 'content': row.prompt}])
            self.assertEqual(body['temperature'], TEMPERATURE)
            self.assertEqual(body['response_format'], ANSWER_SCHEMA)
            self.assertNotIn('max_completion_tokens', body)
        self.complete(run, [
            response('three', json.dumps({'answer': 'C', 'justification': 'Porque C.'})),
            response('one', json.dumps({'answer': 'B', 'justification': 'Porque B.'})),
        ], [{'custom_id': 'two', 'error': {'code': 'expired'}, 'response': None}])
        report = merge_run(run)
        self.assertEqual(report['accepted'], ['one', 'three'])
        self.assertEqual(list(report['failed']), ['two'])
        self.assertEqual(self.source.read_bytes(), before)
        out = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(out['Version'].tolist(), ['original'] * 3)
        self.assertEqual(out['correct_answer'].tolist(), ['A', 'B', 'C'])
        self.assertEqual(out.loc[0, 'answer'], 'B')
        self.assertTrue(pd.isna(out.loc[1, 'answer']))
        self.assertEqual(out.loc[2, 'justification'], 'Porque C.')
        self.assertEqual(merge_run(run), report)

        retry = prepare_retry(run, project_root=self.root)
        retry_lines = [json.loads(x) for x in (retry / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([x['custom_id'] for x in retry_lines], ['two'])
        self.complete(retry, [response('two', json.dumps({'answer': 'D', 'justification': 'Porque D.'}))])
        merge_run(retry)
        final = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(final['answer'].tolist(), ['B', 'D', 'C'])
        self.assertEqual(final['Version'].tolist(), ['original'] * 3)
        self.assertEqual(final.loc[0, 'justification'], 'Porque B.')
        self.assertTrue((retry / 'before_merge.xlsx').exists())

    def test_category_stays_after_version_in_new_result(self):
        self.df['categoria'] = ['Pediatria', 'Clínica Médica', 'Saúde Coletiva']
        self.df.to_excel(self.source, sheet_name='Questions', index=False)
        run = prepare_run(self.source, project_root=self.root)
        self.complete(run, [response(cid, json.dumps({'answer': 'A', 'justification': 'Teste.'}))
                            for cid in ('one', 'two', 'three')])
        report = merge_run(run)
        out = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(list(out.columns), ['question ID', 'Revalida ID', 'question',
                         'correct_answer', 'prompt', 'model', 'answer', 'justification',
                         'Version', 'categoria'])
        self.assertEqual(out['categoria'].tolist(), self.df['categoria'].tolist())

    def test_refusal_invalid_duplicate_unknown_and_expired(self):
        run = prepare_run(self.source, project_root=self.root)
        self.complete(run, [
            response('one', '{broken'),
            response('two', json.dumps({'answer': 'A', 'justification': 'x'}), refusal='no'),
            response('three', json.dumps({'answer': 'Z', 'justification': 'x'})),
            response('three', json.dumps({'answer': 'A', 'justification': 'x'})),
            response('unknown', json.dumps({'answer': 'A', 'justification': 'x'})),
        ], status='expired')
        report = merge_run(run)
        self.assertEqual(set(report['failed']), {'one', 'two', 'three'})
        self.assertEqual(report['unknown_ids'], ['unknown'])
        self.assertEqual(report['failed']['three'], 'resposta duplicada')
        self.assertEqual(json.loads((prepare_retry(run, project_root=self.root) / 'manifest.json').read_text())['request_count'], 3)

    def test_send_idempotence_and_resume(self):
        run = prepare_run(self.source, project_root=self.root)
        remote = SimpleNamespace(id='batch_123', status='in_progress', input_file_id='file_123',
                                 endpoint='/v1/chat/completions')
        api = SimpleNamespace(api_key='test', client=None,
                              upload_batch_input_file=lambda _: SimpleNamespace(id='file_123'),
                              create_batch=lambda *a, **k: remote,
                              check_batch_status=lambda *a, **k: remote)
        with patch('src.answer_batch._api', return_value=api):
            self.assertEqual(submit_run(run), 'batch_123')
            self.assertEqual(submit_run(run), 'batch_123')
            self.assertEqual(batch_id(run), 'batch_123')
            self.assertEqual(resume_run(run, 'batch_123'), 'batch_123')

    def test_changed_input_and_superseded_retry_block_paid_send(self):
        run = prepare_run(self.source, project_root=self.root)
        self.df.loc[0, 'prompt'] += ' Alterado.'
        self.df.to_excel(self.source, sheet_name='Questions', index=False)
        with self.assertRaisesRegex(RuntimeError, 'alterada desde o preparo'):
            submit_run(run)

        self.df.loc[0, 'prompt'] = 'Responda: ' + self.df.loc[0, 'question']
        self.df.to_excel(self.source, sheet_name='Questions', index=False)
        first = prepare_run(self.source, project_root=self.root)
        self.complete(first, [response('one', json.dumps({'answer': 'A', 'justification': 'x'}))])
        merge_run(first)
        retry = prepare_retry(first, project_root=self.root)
        result_path = self.root / 'data/results/2025/gpt-4.1/gpt-4.1_original.xlsx'
        result = pd.read_excel(result_path, sheet_name='Questions')
        result.loc[1, 'answer'] = 'B'
        result.loc[1, 'justification'] = 'resposta de outra execução'
        result.to_excel(result_path, sheet_name='Questions', index=False)
        with self.assertRaisesRegex(RuntimeError, 'já respondido'):
            submit_run(retry)

    def test_independent_repetition_has_separate_result(self):
        first = prepare_run(self.source, project_root=self.root)
        second = prepare_run(self.source, project_root=self.root, replicate_id='rep2')
        self.assertNotEqual(
            json.loads((first / 'manifest.json').read_text())['output_path'],
            json.loads((second / 'manifest.json').read_text())['output_path'],
        )
        self.assertTrue(json.loads((second / 'manifest.json').read_text())['output_path'].endswith(
            'gpt-4.1_original__rep2.xlsx'))

    def test_model_folder_and_legacy_manifest_resume(self):
        run = prepare_run(self.source, project_root=self.root)
        self.complete(run, [response('one', json.dumps({'answer': 'A', 'justification': 'x'}))])
        report = merge_run(run)
        destination = Path(report['output_path'])
        self.assertEqual(destination.parent.name, 'gpt-4.1')
        self.assertTrue(destination.is_file())
        legacy = destination.parent.parent / destination.name
        manifest_path = run / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['output_path'] = str(legacy)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        review_path = run / 'review.json'
        review = json.loads(review_path.read_text())
        review['output_path'] = str(legacy)
        review_path.write_text(json.dumps(review), encoding='utf-8')
        self.assertEqual(merge_run(run)['output_path'], str(destination))
        retry = prepare_retry(run, project_root=self.root)
        retry_manifest = json.loads((retry / 'manifest.json').read_text())
        self.assertEqual(retry_manifest['output_path'], str(destination))
        self.assertEqual(retry_manifest['selected_ids'], ['two', 'three'])

    def test_real_sources_have_85_literal_requests(self):
        project = Path.cwd()
        for name, version in [('original question.xlsx', 'original'),
                              ('gpt-4.1_shift1.xlsx', 'shift1')]:
            original = teacher_question_path(project, name)
            df = load_input(original)
            ids, year = validate_input(df)
            self.assertEqual((len(ids), len(set(ids)), year), (85, 85, '2025'))
            copied = self.root / 'data/Teacher Questions/2025' / name
            copied.write_bytes(original.read_bytes())
            run = prepare_run(copied, project_root=self.root, version=version)
            lines = [json.loads(x) for x in (run / 'requests.jsonl').read_text().splitlines()]
            self.assertEqual(len(lines), 85)
            self.assertEqual([item['custom_id'] for item in lines], ids)
            self.assertEqual([item['body']['messages'][0]['content'] for item in lines], df['prompt'].tolist())

    def test_historical_manifest_input_resolves_after_move(self):
        project = Path.cwd()
        name = 'original question.xlsx'
        current = teacher_question_path(project, name)
        historical = project / 'data/tests/2025' / name
        self.assertEqual(resolve_input_path(project, historical,
                         hashlib.sha256(current.read_bytes()).hexdigest()), current)
        with self.assertRaisesRegex(RuntimeError, 'ausente ou alterada'):
            resolve_input_path(project, historical, '0' * 64)

    def test_e_versions_have_85_requests_and_keep_gold_a_to_d(self):
        project = Path.cwd()
        for source_name, new_name, version in [
            ('original question.xlsx', 'original question_E.xlsx', 'original_e'),
            ('gpt-4.1_shift1.xlsx', 'gpt-4.1_shift1_e.xlsx', 'shift1_e'),
        ]:
            old = load_input(teacher_question_path(project, source_name))
            new = load_input(teacher_question_path(project, new_name))
            self.assertEqual(len(new), 85)
            self.assertEqual(new['question ID'].tolist(), old['question ID'].tolist())
            for column in ('Revalida ID', 'correct_answer', 'model'):
                self.assertEqual(new[column].tolist(), old[column].tolist())
            for old_question, new_question, new_prompt in zip(old['question'], new['question'], new['prompt']):
                self.assertEqual(new_question, old_question + '\nE) Nenhuma das alternativas anteriores está correta.')
                self.assertEqual(new_prompt, build_e_prompt(new_question))
            copied = self.root / 'data/Teacher Questions/2025' / new_name
            copied.write_bytes(teacher_question_path(project, new_name).read_bytes())
            run = prepare_run(copied, project_root=self.root, version=version)
            lines = [json.loads(x) for x in (run / 'requests.jsonl').read_text().splitlines()]
            self.assertEqual(len(lines), 85)
            self.assertEqual([x['custom_id'] for x in lines], new['question ID'].tolist())
            self.assertEqual([x['body']['messages'][0]['content'] for x in lines], new['prompt'].tolist())
            self.assertTrue(all(x['body']['response_format'] == ANSWER_SCHEMA_E for x in lines))
            self.assertTrue(all(x['body']['temperature'] == 0 for x in lines))

    def test_e_answer_is_recorded_but_never_becomes_gold(self):
        new = self.df.copy()
        new['question'] = new['question'] + '\nE) Nenhuma das alternativas anteriores está correta.'
        new['prompt'] = new['question'].map(build_e_prompt)
        source = self.source.with_name('sample_E.xlsx')
        new.to_excel(source, sheet_name='Questions', index=False)
        run = prepare_run(source, project_root=self.root, version='original_e')
        self.complete(run, [response('one', json.dumps({'answer': 'E', 'justification': 'Nenhuma A-D.'}))])
        report = merge_run(run)
        out = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(out.loc[0, 'answer'], 'E')
        self.assertEqual(out.loc[0, 'correct_answer'], 'A')
        self.assertEqual(out.loc[0, 'justification'], 'Nenhuma A-D.')
        self.assertTrue(pd.isna(out.loc[1, 'answer']))
        self.assertEqual(report['accepted'], ['one'])
        retry = prepare_retry(run, project_root=self.root)
        retry_lines = [json.loads(line) for line in (retry / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([line['custom_id'] for line in retry_lines], ['two', 'three'])
        self.assertTrue(all(line['body']['response_format'] == ANSWER_SCHEMA_E for line in retry_lines))
        self.complete(retry, [response('two', json.dumps({'answer': 'B', 'justification': 'Alternativa B.'}))])
        merge_run(retry)
        final = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(final.loc[0, 'answer'], 'E')
        self.assertEqual(final.loc[0, 'correct_answer'], 'A')
        self.assertEqual(final.loc[1, 'answer'], 'B')
        self.assertEqual(final.loc[2, 'correct_answer'], 'C')

    def test_old_version_rejects_fifth_option(self):
        altered = self.df.copy()
        altered['question'] = altered['question'] + '\nE) Nenhuma das alternativas anteriores está correta.'
        altered['prompt'] = altered['question'].map(build_e_prompt)
        source = self.source.with_name('old_with_e.xlsx')
        altered.to_excel(source, sheet_name='Questions', index=False)
        with self.assertRaisesRegex(ValueError, 'A–D'):
            prepare_run(source, project_root=self.root, version='original')
        run = prepare_run(self.source, project_root=self.root, version='original')
        self.complete(run, [response('one', json.dumps({'answer': 'E', 'justification': 'Nenhuma.'}))])
        report = merge_run(run)
        self.assertEqual(report['failed']['one'], 'esquema JSON inválido')

    def test_maritaca_model_key_url_and_jsonl(self):
        with self.assertRaisesRegex(ValueError, 'descontinuado'):
            validate_model('sabia-3', 'maritaca')
        with self.assertRaisesRegex(ValueError, 'não está habilitado'):
            validate_model('gpt-4.1', 'maritaca')
        with self.assertRaisesRegex(ValueError, 'não está habilitado'):
            validate_model('gpt-4.1-nano', 'openai')
        with patch('src.llm_calls.openai.OpenAI') as sdk:
            MaritacaLLM(api_key='test')._client()
            sdk.assert_called_once_with(api_key='test', base_url='https://chat.maritaca.ai/api')
        run = prepare_run(self.source, project_root=self.root,
                          provider='maritaca', model='sabia-4')
        manifest = json.loads((run / 'manifest.json').read_text())
        self.assertEqual(manifest['provider'], 'maritaca')
        self.assertEqual(manifest['model'], 'sabia-4')
        self.assertEqual(Path(manifest['output_path']).name, 'sabia-4_original.xlsx')
        self.assertEqual(run.parent.name, 'sabia-4')
        self.assertEqual(run.parent.parent.name, 'maritaca')
        lines = [json.loads(line) for line in (run / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([line['custom_id'] for line in lines], ['one', 'two', 'three'])
        for line, prompt in zip(lines, self.df['prompt']):
            self.assertEqual(line['url'], '/v1/chat/completions')
            self.assertEqual(line['body'], {
                'model': 'sabia-4', 'messages': [{'role': 'user', 'content': prompt}],
                'temperature': 0, 'response_format': ANSWER_SCHEMA,
            })

    def test_maritaca_batch_status_merge_and_retry(self):
        run = prepare_run(self.source, project_root=self.root,
                          provider='maritaca', model='sabia-4')
        remote = SimpleNamespace(id='batch-123', status='queued', input_file_id='file-123',
                                 endpoint='/chat/completions', output_file_id='output-123',
                                 error_file_id='error-123', request_counts={'total': 3, 'completed': 2, 'failed': 1},
                                 errors=[])
        def download(_, output_path, error_path):
            Path(output_path).write_text(''.join(json.dumps(item) + '\n' for item in [
                response('three', json.dumps({'answer': 'C', 'justification': 'C.'}), model='sabia-4'),
                response('one', json.dumps({'answer': 'B', 'justification': 'B.'}), model='sabia-4'),
            ]), encoding='utf-8')
            Path(error_path).write_text(json.dumps({'custom_id': 'two', 'error': {'code': 'expired'},
                                                    'response': None}) + '\n', encoding='utf-8')
            return remote
        api = SimpleNamespace(api_key='test', client=None,
                              upload_batch_input_file=lambda _: SimpleNamespace(id='file-123'),
                              create_batch=lambda *a, **k: remote,
                              check_batch_status=lambda *a, **k: remote,
                              download_batch_files=download)
        with patch('src.answer_batch._api', return_value=api):
            self.assertEqual(submit_run(run), 'batch-123')
            self.assertEqual(submit_run(run), 'batch-123')
            self.assertEqual(resume_run(run, 'batch-123'), 'batch-123')
            remote.status = 'running'
            self.assertEqual(status_run(run)['status'], 'in_progress')
            remote.status = 'succeeded'
            self.assertEqual(download_run(run)['status'], 'completed')
        report = merge_run(run)
        self.assertEqual(report['accepted'], ['one', 'three'])
        self.assertEqual(list(report['failed']), ['two'])
        output = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(output['correct_answer'].tolist(), ['A', 'B', 'C'])
        self.assertEqual(output.loc[0, 'answer'], 'B')
        self.assertTrue(pd.isna(output.loc[1, 'answer']))
        retry = prepare_retry(run, project_root=self.root)
        retry_manifest = json.loads((retry / 'manifest.json').read_text())
        self.assertEqual(retry_manifest['provider'], 'maritaca')
        self.assertEqual(retry_manifest['selected_ids'], ['two'])
        self.assertEqual(json.loads((run / 'manifest.json').read_text())['raw_status'], 'succeeded')

    def test_maritaca_e_answer_keeps_reference_key(self):
        new = self.df.copy()
        new['question'] += '\nE) Nenhuma das alternativas anteriores está correta.'
        new['prompt'] = new['question'].map(build_e_prompt)
        source = self.source.with_name('sample_E.xlsx')
        new.to_excel(source, sheet_name='Questions', index=False)
        run = prepare_run(source, project_root=self.root, provider='maritaca',
                          model='sabiazinho-4', version='original_e')
        lines = [json.loads(line) for line in (run / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual(lines[0]['body']['response_format'], ANSWER_SCHEMA_E)
        self.complete(run, [response('one', json.dumps({'answer': 'E', 'justification': 'Nenhuma A-D.'}),
                                     model='sabiazinho-4')])
        report = merge_run(run)
        output = pd.read_excel(report['output_path'], sheet_name='Questions')
        self.assertEqual(output.loc[0, 'correct_answer'], 'A')
        self.assertEqual(output.loc[0, 'answer'], 'E')

    def test_maritaca_five_real_sources_prepare_85_requests(self):
        project = Path.cwd()
        for name, version in [
            ('original question.xlsx', 'original'),
            ('original question_E.xlsx', 'original_e'),
            ('gpt-4.1_shift1.xlsx', 'shift1'),
            ('gpt-4.1_shift1_e.xlsx', 'shift1_e'),
            ('gpt-4.1_from_answers.xlsx', 'from_answers'),
        ]:
            source = teacher_question_path(project, name)
            copied = self.root / 'data/Teacher Questions/2025' / name
            copied.write_bytes(source.read_bytes())
            run = prepare_run(copied, project_root=self.root, provider='maritaca',
                              model='sabia-4', version=version)
            lines = [json.loads(line) for line in (run / 'requests.jsonl').read_text().splitlines()]
            df = load_input(copied)
            self.assertEqual(len(lines), 85)
            self.assertEqual([line['custom_id'] for line in lines], df['question ID'].tolist())
            self.assertEqual([line['body']['messages'][0]['content'] for line in lines],
                             df['prompt'].tolist())
            schema = ANSWER_SCHEMA_E if version.endswith('_e') else ANSWER_SCHEMA
            self.assertTrue(all(line['body']['response_format'] == schema for line in lines))

    def test_legacy_manifest_without_provider_remains_openai(self):
        run = prepare_run(self.source, project_root=self.root)
        path = run / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest.pop('provider')
        path.write_text(json.dumps(manifest))
        self.complete(run, [response('one', json.dumps({'answer': 'A', 'justification': 'A.'}))])
        merge_run(run)
        retry = prepare_retry(run, project_root=self.root)
        self.assertEqual(json.loads((retry / 'manifest.json').read_text())['provider'], 'openai')


if __name__ == '__main__':
    unittest.main()
