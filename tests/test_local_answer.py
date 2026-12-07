import json
import shutil
import tempfile
import unittest
from pathlib import Path

import nbformat
import pandas as pd

from src.local_answer import (
    output_schema, parse_answer, pending, prepare_run, reconcile, run_pass, status,
)
from src.answer_batch import load_input, teacher_question_path, validate_input


QUESTION = 'Paciente com febre.\nA) Conduta A\nB) Conduta B\nC) Conduta C\nD) Conduta D'


class LocalAnswerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'src').mkdir()
        (self.root / 'src/local_answer.py').write_text('test fixture')
        folder = self.root / 'data/Teacher Questions/2025'
        folder.mkdir(parents=True)
        self.source = folder / 'sample.xlsx'
        self.df = pd.DataFrame({
            'question ID': ['id1', 'id2', 'id3'], 'Revalida ID': [2025] * 3,
            'question': [QUESTION] * 3, 'correct_answer': ['A', 'B', 'C'],
            'prompt': [f'Responda à questão {i}: {QUESTION}' for i in range(3)],
            'model': ['original'] * 3,
        })
        self.df.to_excel(self.source, sheet_name='Questions', index=False)
        self.lengths = {cid: 100 for cid in self.df['question ID']}

    def prepare(self, **kwargs):
        return prepare_run(self.source, project_root=self.root,
                           model_id='Qwen/Qwen2.5-7B-Instruct', revision='test-revision',
                           version='original', lengths=self.lengths,
                           max_model_len=1024, chunk_size=2, **kwargs)

    def test_parser_and_version_alphabet(self):
        valid = '{"answer":"A","justification":"Porque A."}'
        self.assertEqual(parse_answer(valid, version='original', finish_reason='stop'), ('A', 'Porque A.'))
        self.assertEqual(parse_answer('```json\n' + valid + '\n```', version='original', finish_reason='stop')[0], 'A')
        self.assertEqual(parse_answer('Texto: ' + valid + ' fim', version='original', finish_reason='stop')[0], 'A')
        self.assertEqual(output_schema('original_e')['properties']['answer']['enum'], list('ABCDE'))
        with self.assertRaisesRegex(ValueError, 'alternativa'):
            parse_answer('{"answer":"E","justification":"Nenhuma."}', version='original', finish_reason='stop')
        self.assertEqual(parse_answer('{"answer":"E","justification":"Nenhuma."}', version='original_e', finish_reason='stop')[0], 'E')
        for text in ('A', '{}', '{"answer":"A"}',
                     '{"answer":"A","justification":""}',
                     '{"answer":"A","justification":"x","extra":1}',
                     valid + valid, '[' + valid + ']'):
            with self.assertRaises(ValueError):
                parse_answer(text, version='original', finish_reason='stop')
        with self.assertRaisesRegex(ValueError, 'interrompida'):
            parse_answer(valid, version='original', finish_reason='length')

    def test_retries_resume_and_provenance(self):
        run = self.prepare()
        calls = {'id1': 0, 'id2': 0, 'id3': 0}
        seen = []

        def infer(prompts, temperature, max_tokens, schema):
            outputs = []
            for prompt in prompts:
                index = self.df['prompt'].tolist().index(prompt)
                cid = self.df.loc[index, 'question ID']
                calls[cid] += 1
                seen.append((cid, temperature, max_tokens))
                if cid == 'id1':
                    outputs.append({'text': '{"answer":"A","justification":"x"}', 'finish_reason': 'stop'})
                elif cid == 'id2' and calls[cid] < 4:
                    outputs.append({'text': 'resposta B', 'finish_reason': 'stop'})
                elif cid == 'id3' and calls[cid] == 1:
                    outputs.append({'text': '{"answer":"C"', 'finish_reason': 'length'})
                else:
                    letter = 'B' if cid == 'id2' else 'C'
                    outputs.append({'text': json.dumps({'answer': letter, 'justification': 'válida'}), 'finish_reason': 'stop'})
            return outputs

        first = run_pass(run, infer, max_attempt=1)
        self.assertEqual(first['groups'], 2)
        self.assertEqual(status(run)['accepted'], 1)
        self.assertEqual(run_pass(run, infer, max_attempt=1)['groups'], 0)
        rest = run_pass(run, infer, max_attempt=4)
        self.assertEqual(rest['pending'], 0)
        self.assertEqual(status(run)['accepted'], 3)
        self.assertIn(('id3', 0.0, 512), seen)
        self.assertIn(('id2', 0.1, 256), seen)
        output = pd.read_excel(rest['report']['result_path'], sheet_name='Questions')
        self.assertEqual(output['answer'].tolist(), ['A', 'B', 'C'])
        self.assertEqual(output['correct_answer'].tolist(), ['A', 'B', 'C'])
        self.assertEqual(output['question ID'].tolist(), ['id1', 'id2', 'id3'])
        raw = list(run.glob('attempt_group_*.json'))
        self.assertEqual(len(raw), 6)
        self.assertTrue(list(run.glob('before_merge_*.xlsx')))
        with self.assertRaisesRegex(RuntimeError, 'parâmetros diferentes'):
            self.prepare(max_tokens=128)
        resumed = self.prepare()
        self.assertEqual(pending(resumed), [])

    def test_raw_out_of_order_and_mismatched_prompt(self):
        run = self.prepare()
        records = []
        for cid in ('id3', 'id1'):
            prompt = self.df.set_index('question ID').loc[cid, 'prompt']
            import hashlib
            records.append({'question_id': cid, 'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
                            'attempt': 1, 'temperature': 0.0, 'max_tokens': 256,
                            'finish_reason': 'stop', 'text': '{"answer":"A","justification":"x"}',
                            'error': None})
        artifact = run / 'attempt_group_000000.json'
        artifact.write_text(json.dumps(records))
        report = reconcile(run)
        self.assertEqual(set(report['accepted']), {'id1', 'id3'})
        self.assertEqual([x['question_id'] for x in pending(run)], ['id2'])
        records[0]['prompt_sha256'] = 'wrong'
        artifact.write_text(json.dumps(records))
        with self.assertRaisesRegex(RuntimeError, 'prompt divergente'):
            reconcile(run)

    def test_notebook_code_syntax(self):
        notebook = nbformat.read('Answer Questions Local.ipynb', as_version=4)
        self.assertEqual(notebook.cells[0].cell_type, 'markdown')
        for index, cell in enumerate(notebook.cells):
            if cell.cell_type == 'code':
                if cell.source.lstrip().startswith('%pip'):
                    continue
                compile(cell.source, f'cell_{index}', 'exec')

    def test_five_real_inputs(self):
        cases = [('original question.xlsx', 'original'),
                 ('original question_E.xlsx', 'original_e'),
                 ('gpt-4.1_shift1.xlsx', 'shift1'),
                 ('gpt-4.1_shift1_e.xlsx', 'shift1_e'),
                 ('gpt-4.1_from_answers.xlsx', 'from_answers')]
        for filename, version in cases:
            with self.subTest(version=version):
                frame = load_input(teacher_question_path(Path.cwd(), filename))
                ids, year = validate_input(frame, version=version)
                self.assertEqual((len(ids), len(set(ids)), year), (85, 85, '2025'))
                self.assertEqual(len(output_schema(version)['properties']['answer']['enum']),
                                 5 if version.endswith('_e') else 4)

    def test_real_e_exam_mock_inference_preserves_source(self):
        original = teacher_question_path(Path.cwd(), 'original question_E.xlsx')
        target = self.source.parent / original.name
        shutil.copy2(original, target)
        before = target.read_bytes()
        frame = load_input(target)
        lengths = {cid: 300 for cid in frame['question ID']}
        run = prepare_run(target, project_root=self.root,
                          model_id='Qwen/Qwen2.5-7B-Instruct', revision='test-revision',
                          version='original_e', lengths=lengths, max_model_len=1024,
                          chunk_size=4)
        def infer(prompts, temperature, max_tokens, schema):
            self.assertEqual(temperature, 0)
            self.assertEqual(schema['properties']['answer']['enum'], list('ABCDE'))
            return [{'text': '{"answer":"E","justification":"Teste simulado."}',
                     'finish_reason': 'stop'} for _ in prompts]
        run_pass(run, infer, max_attempt=1)
        final = status(run)
        self.assertEqual((final['total'], final['accepted'], final['exhausted']), (85, 85, 0))
        self.assertEqual(target.read_bytes(), before)
        result = pd.read_excel(final['result_path'])
        self.assertEqual(result['question ID'].tolist(), frame['question ID'].tolist())
        self.assertEqual(result['correct_answer'].tolist(), frame['correct_answer'].tolist())
        self.assertEqual(set(result['answer']), {'E'})


if __name__ == '__main__':
    unittest.main()
