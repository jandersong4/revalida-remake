import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

from src.llm_calls import OpenAILLM
from src.question_batch import (
    MODEL, QUESTION_SCHEMA, TEMPERATURE, _response_question, batch_id, merge_run, prepare_retry,
    prepare_run, resume_run, status_run, submit_run,
)


ORIGINAL = 'Enunciado original.\n\nA) Alfa.\nB) Beta.\nC) Gama.\nD) Delta.'
REWRITTEN = 'Enunciado novo.\n\nA) Alfa.\nB) Beta.\nC) Gama.\nD) Delta.'


def prompt(answer):
    return ('Você é um especialista em educação médica e docente com experiência na '
            'elaboração de questões para a prova Revalida.\n\n'
            f'Considerando a\u00a0 seguinte questão original:\n{ORIGINAL}\n\n'
            f'Escreva somente o enunciado para que a alternativa correta seja {answer}. '
            'Garanta a validade do novo enunciado.\n\n'
            'Retorne somente um JSON válido: {"question":"..."}')


def result(cid, content=None, *, status=200, finish='stop', refusal=None):
    return {
        'custom_id': cid,
        'response': {'status_code': status, 'body': {'choices': [{
            'finish_reason': finish,
            'message': {'content': content, 'refusal': refusal},
        }]}},
        'error': None,
    }


class QuestionBatchTests(unittest.TestCase):
    def test_italic_markup_is_cosmetic_but_word_changes_are_rejected(self):
        original = 'Enunciado.\nA) *Delirium tremens*; conduta.\nB) Beta.\nC) Gama.\nD) Delta.'
        cosmetic = 'Novo enunciado.\nA) Delirium tremens; conduta.\nB) Beta.\nC) Gama.\nD) Delta.'
        self.assertEqual(_response_question(result('one', json.dumps({'question': cosmetic})), original), cosmetic)
        changed = cosmetic.replace('conduta', 'outra conduta')
        with self.assertRaisesRegex(ValueError, 'alternativa alterada'):
            _response_question(result('one', json.dumps({'question': changed})), original)

    def test_line_breaks_within_options_can_be_replaced_by_one_space(self):
        original = ORIGINAL.replace('Gama.', 'Tomografia\n\ncomputadorizada.')
        reflowed = REWRITTEN.replace('Gama.', 'Tomografia computadorizada.')
        self.assertEqual(_response_question(result('one', json.dumps({'question': reflowed})), original), reflowed)
        for changed in ('Tomografiacomputadorizada.', 'Tomografia  computadorizada.', 'Tomografia computadorizada!'):
            with self.subTest(changed=changed):
                response = result('one', json.dumps({'question': reflowed.replace('Tomografia computadorizada.', changed)}))
                with self.assertRaisesRegex(ValueError, 'alternativa alterada'):
                    _response_question(response, original)
        with self.assertRaisesRegex(ValueError, 'fora de ordem'):
            _response_question(result('one', json.dumps({'question': reflowed.replace('D)', 'B)')})), original)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        data = self.root / 'data'
        data.mkdir()
        self.source = data / 'sample.csv'
        df = pd.DataFrame({
            'question ID': ['one', 'two', 'three'],
            'Revalida ID': [1, 2, 3],
            'original question': [ORIGINAL] * 3,
            'Original Answer': ['A', 'B', 'C'],
            'prompt': [prompt('B'), prompt('C'), prompt('D')],
        })
        df.to_csv(self.source, index=False)

    def complete_locally(self, run, output, errors=(), status='completed'):
        (run / 'output.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in output))
        (run / 'errors.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in errors))
        path = run / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['status'] = status
        manifest['downloaded_at'] = 'synthetic'
        path.write_text(json.dumps(manifest))

    def test_jsonl_and_selective_retry_preserve_accepted_rows(self):
        csv_hash = self.source.read_bytes()
        run = prepare_run(self.source, project_root=self.root)
        lines = [json.loads(x) for x in (run / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([x['custom_id'] for x in lines], ['one', 'two', 'three'])
        self.assertEqual(lines[0]['body']['messages'][0]['content'], prompt('B'))
        self.assertEqual(lines[0]['body']['response_format'], QUESTION_SCHEMA)
        self.assertEqual(lines[0]['body']['temperature'], TEMPERATURE)
        self.assertNotIn('max_completion_tokens', lines[0]['body'])
        self.assertNotIn('max_tokens', lines[0]['body'])
        self.assertEqual(OpenAILLM().validate_jsonl_batch_file(
            run / 'requests.jsonl', expected_ids=['one', 'two', 'three'],
            model=MODEL, temperature=TEMPERATURE, response_format=QUESTION_SCHEMA)['count'], 3)

        altered = REWRITTEN.replace('B) Beta.', 'B) Alterada.')
        self.complete_locally(run, [
            result('three', json.dumps({'question': altered})),
            result('one', json.dumps({'question': REWRITTEN})),
        ], [{'custom_id': 'two', 'response': None, 'error': {'code': 'expired'}}])
        review = merge_run(run)
        self.assertEqual(review['accepted'], ['one'])
        self.assertEqual(set(review['failed']), {'two', 'three'})
        self.assertEqual(self.source.read_bytes(), csv_hash)
        out = pd.read_excel(review['output_path'])
        self.assertEqual(out.loc[0, 'New Question'], REWRITTEN)
        self.assertEqual(out.loc[0, 'correct_answer'], 'B')
        self.assertTrue(pd.isna(out.loc[1, 'New Question']))
        self.assertTrue(pd.isna(out.loc[2, 'correct_answer']))

        retry = prepare_retry(run, project_root=self.root)
        retry_lines = [json.loads(x) for x in (retry / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([x['custom_id'] for x in retry_lines], ['two', 'three'])
        self.complete_locally(retry, [
            result('three', json.dumps({'question': REWRITTEN})),
            result('two', json.dumps({'question': REWRITTEN})),
        ])
        second = merge_run(retry)
        final = pd.read_excel(second['output_path'])
        self.assertEqual(final['correct_answer'].tolist(), ['B', 'C', 'D'])
        self.assertEqual(final.loc[0, 'New Question'], REWRITTEN)
        self.assertTrue((retry / 'before_merge.xlsx').exists())

    def test_rejection_and_no_duplicate_ids(self):
        run = prepare_run(self.source, project_root=self.root)
        self.complete_locally(run, [
            result('one', 'invalid JSON'),
            result('two', json.dumps({'question': REWRITTEN}), refusal='refused'),
            result('three', json.dumps({'question': REWRITTEN}), finish='length'),
        ], status='expired')
        review = merge_run(run)
        self.assertEqual(set(review['failed']), {'one', 'two', 'three'})
        retry = prepare_retry(run, project_root=self.root)
        self.assertEqual(json.loads((retry / 'manifest.json').read_text())['request_count'], 3)
        with self.assertRaises(ValueError):
            OpenAILLM().validate_jsonl_batch_file(
                run / 'requests.jsonl', expected_ids=['one', 'one', 'three'],
                model=MODEL, temperature=TEMPERATURE, response_format=QUESTION_SCHEMA)

    def test_submission_idempotence_and_resume_by_id(self):
        run = prepare_run(self.source, project_root=self.root)
        uploaded = SimpleNamespace(id='file_123')
        remote = SimpleNamespace(
            id='batch_123', status='in_progress', input_file_id='file_123',
            endpoint='/v1/chat/completions', output_file_id=None,
            error_file_id=None, request_counts=None, errors=None,
        )
        api = Mock()
        api.upload_batch_input_file.return_value = uploaded
        api.create_batch.return_value = remote
        api.check_batch_status.return_value = remote
        with patch('src.question_batch._api', return_value=api):
            self.assertEqual(submit_run(run), 'batch_123')
            self.assertEqual(submit_run(run), 'batch_123')
            self.assertEqual(api.create_batch.call_count, 1)
            self.assertEqual(batch_id(run), 'batch_123')
            self.assertEqual(status_run(run)['status'], 'in_progress')
            id_file = run / 'sample_batch_id.txt'
            id_file.unlink()
            self.assertEqual(resume_run(run, 'batch_123'), 'batch_123')
            self.assertEqual(batch_id(run), 'batch_123')

    def test_changed_input_blocks_submission(self):
        run = prepare_run(self.source, project_root=self.root)
        self.source.write_text(self.source.read_text() + '\n')
        with self.assertRaisesRegex(RuntimeError, 'Planilha alterada'):
            submit_run(run)

    def test_superseded_retry_cannot_be_submitted(self):
        run = prepare_run(self.source, project_root=self.root)
        path = run / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['status'] = 'superseded'
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RuntimeError, 'não está preparada'):
            submit_run(run)


if __name__ == '__main__':
    unittest.main()
