"""Verificações locais do fluxo half_1/half_2, sem chamadas remotas."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.datasets import HISTORICAL, teacher_dir

from openpyxl import load_workbook

from src import half_batch
from src import question_batch as base

ROOT = Path(__file__).resolve().parents[1]


def response(cid, question):
    return {'custom_id': cid, 'response': {'status_code': 200, 'body': {
        'choices': [{'finish_reason': 'stop', 'message': {
            'content': json.dumps({'question': question}, ensure_ascii=False)}}]}}}


class HalfBatchTest(unittest.TestCase):
    def test_inputs_and_structural_merge(self):
        for version, filename in half_batch.VERSIONS.items():
            with self.subTest(version=version), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                temp_root = Path(tmp)
                source = temp_root / 'data/prontos' / filename
                source.parent.mkdir(parents=True)
                shutil.copy2(ROOT / 'data/prontos' / filename, source)
                book = load_workbook(source)
                sheet = book['Questions']
                for row_number in range(2, sheet.max_row + 1):
                    sheet.cell(row_number, 7).value = None
                    sheet.cell(row_number, 8).value = None
                book.save(source)
                frame = base.load_input(source, 'Questions')
                ids = half_batch.validate_input(frame, version)
                self.assertEqual(len(ids), 85)
                run = half_batch.prepare_run(source, project_root=temp_root, version=version,
                                             sheet_name='Questions', selected_ids=ids[:2])
                manifest = base._manifest(run)
                self.assertEqual(manifest['version'], version)
                requests = base._read_jsonl(run / 'requests.jsonl')
                self.assertEqual([x['custom_id'] for x in requests], ids[:2])
                for request, (_, row) in zip(requests, frame.iloc[:2].iterrows()):
                    self.assertEqual(request['body']['messages'][0]['content'], row['prompt'])
                items = []
                for index, row in frame.iloc[:2].iterrows():
                    _, options = base.alternatives(row['original question'])
                    fragment = row['partial enunciado']
                    if index == 0:
                        stem = 'Novo enunciado com fragmento reescrito.'
                    else:
                        stem = 'Novo enunciado, mas com alternativa alterada.'
                    options_text = [base._alternative_text(option) for option in options]
                    if index == 1:
                        options_text[0] += ' (alterada)'
                    question = stem + '\n\n' + '\n'.join(
                        f'{letter}) {base._alternative_text(option)}'
                        for letter, option in zip('ABCD', options_text))
                    items.append(response(row['question ID'], question))
                (run / 'output.jsonl').write_text('\n'.join(json.dumps(item, ensure_ascii=False)
                                                             for item in reversed(items)) + '\n')
                manifest.update(status='completed', downloaded_at='local test')
                base._save_manifest(run, manifest)
                review = half_batch.merge_run(run)
                self.assertEqual(review['accepted'], ids[:1])
                self.assertEqual(set(review['failed']), set(ids[1:2]))
                merged = base.load_input(source, 'Questions')
                self.assertEqual(merged.loc[0, 'correct_answer'], merged.loc[0, 'Original Answer'])
                self.assertTrue(merged.loc[0, 'New Question'])
                self.assertTrue(merged.loc[1, 'New Question'] != merged.loc[1, 'New Question'])
                retry = half_batch.prepare_retry(run, project_root=temp_root)
                self.assertEqual(base._manifest(retry)['selected_ids'], ids[1:2])

    def test_final_proof_schema_and_original_answers(self):
        original = teacher_dir(ROOT, HISTORICAL) / 'original question.xlsx'
        for version, filename in half_batch.VERSIONS.items():
            with self.subTest(version=version), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                folder = Path(tmp)
                source = folder / filename
                shutil.copy2(ROOT / 'data/prontos' / filename, source)
                frame = base.load_input(source, 'Questions')
                book = load_workbook(source)
                sheet = book['Questions']
                for row_number, (_, row) in enumerate(frame.iterrows(), 2):
                    _, options = base.alternatives(row['original question'])
                    fragment = row['partial enunciado']
                    stem = (fragment + ' Continuação nova.' if version == 'half_1'
                            else 'Introdução nova.' + fragment)
                    question = stem + '\n\n' + '\n'.join(
                        f'{letter}) {base._alternative_text(option)}'
                        for letter, option in zip('ABCD', options))
                    sheet.cell(row_number, 7, question)
                    sheet.cell(row_number, 8, row['Original Answer'])
                book.save(source)
                output = folder / 'gpt-4.1' / f'gpt-4.1_{version}.xlsx'
                half_batch.build_test_dataset(source, original, output, version=version)
                proof = base.load_input(output, 'Questions')
                self.assertEqual(list(proof), ['question ID', 'Revalida ID', 'question',
                                              'correct_answer', 'prompt', 'model'])
                self.assertEqual(len(proof), 85)
                self.assertEqual(proof['correct_answer'].tolist(), frame['Original Answer'].tolist())
                self.assertEqual(proof['question ID'].tolist(), frame['question ID'].tolist())
                self.assertTrue(output.with_suffix('.provenance.json').is_file())


if __name__ == '__main__':
    unittest.main()
