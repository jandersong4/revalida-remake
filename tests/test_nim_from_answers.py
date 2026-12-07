import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from tests.test_nim_question_generation import FakeNIM
from src import nim_question_generation as nim

ROOT=Path(__file__).resolve().parents[1]
class FromAnswersNIMTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'data/tmp');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  for rel in ['data/prontos/sample_questions/From Answers Prompts.xlsx','data/Teacher Questions/original question.xlsx']:
   p=self.root/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,p)
  self.source=self.root/'data/prontos/sample_questions/From Answers Prompts.xlsx'
  self.rows=nim.storage.validate_input(self.source,'Questions',nim.INPUTS['from_answers'][1])
 def prepare(self):return nim.prepare(self.root,version='from_answers')
 def test_sequential_retry_and_resume(self):
  folder=self.prepare();client=FakeNIM(self.rows,'invalid')
  nim.run_pass(folder,client=client,max_items=1);self.assertEqual(len(client.calls),11)
  self.assertTrue(all(c['prompt']==self.rows[0]['prompt'] and c['enable_thinking'] is False for c in client.calls))
  self.assertNotIn(self.rows[0]['original question'].split('\n',1)[0].strip(),client.calls[0]['prompt'])
  good=FakeNIM(self.rows);nim.run_pass(folder,client=good,max_items=2)
  self.assertEqual(len(good.calls),2);self.assertEqual(nim.report(folder)['accepted'],2)
  nim.run_pass(folder,client=good,max_items=1);self.assertEqual(good.calls[-1]['prompt'],self.rows[2]['prompt'])
  with (folder/'working.csv').open(newline='') as f:work=list(csv.DictReader(f))
  self.assertEqual([r['correct_answer'] for r in work[:3]],[r['Original Answer'] for r in self.rows[:3]])
  self.assertTrue(all(r['question ID'] and r['Revalida ID'] for r in work))
 def test_separate_versions_and_publication(self):
  dest=self.root/'data/Teacher Questions/nemotron-3.5-bolt-e4b';dest.mkdir(parents=True)
  nim.storage.write_json(dest/'model_identity.json',{'model_id':nim.BOLT})
  nim.storage.atomic(dest/'nemotron-3.5-bolt-e4b_shift1.xlsx',b'prior shift')
  folder=self.prepare();state=nim.storage.read_json(folder/'campaign.json')
  self.assertEqual(state['config']['version'],'from_answers')
  for i,row in enumerate(self.rows):
   q='Novo cenário\n'+row['original question'].split('\n',1)[1]
   a={'question ID':row['question ID'],'Revalida ID':row['Revalida ID'],'config':state['config'],'attempt':1,'max_tokens':1200,'prompt_sha256':nim.storage.digest(row['prompt'].encode()),'text':json.dumps({'question':q}),'finish_reason':'stop','usage':{'completion_tokens':300}}
   nim.storage.write_json(folder/'attempts'/f'{i:04d}.json',a)
  path=nim.publish(folder);out=nim.storage.read_table(path)
  self.assertEqual(path.name,'nemotron-3.5-bolt-e4b_from_answers.xlsx');self.assertEqual(len(out),432)
  self.assertEqual([r['correct_answer'] for r in out],[r['Original Answer'] for r in self.rows])
  self.assertTrue(all(r['model']==nim.BOLT for r in out))
  self.assertEqual((dest/'nemotron-3.5-bolt-e4b_shift1.xlsx').read_bytes(),b'prior shift')
  self.assertEqual(nim.publish(folder),path)
 def test_notebook_branches(self):
  n=json.loads((ROOT/'Build From Answers.ipynb').read_text());code='\n'.join(''.join(c['source']) for c in n['cells'] if c['cell_type']=='code')
  for c in n['cells']:
   if c['cell_type']=='code':compile(''.join(c['source']),'cell','exec')
  self.assertIn('version="from_answers"',code);self.assertIn('src.from_answers_batch',code);self.assertIn('RUN_NIM = False',code)

if __name__=='__main__':unittest.main()
