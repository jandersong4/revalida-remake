import json
import shutil
import tempfile
import unittest
from pathlib import Path
from src import nim_question_generation as nim
from tests.test_nim_question_generation import FakeNIM
ROOT=Path(__file__).resolve().parents[1]
class NIMHalfTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'data/tmp');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  for rel in ['data/prontos/sample_questions/half_1_prompt.xlsx','data/prontos/sample_questions/half_2_prompt.xlsx','data/Teacher Questions/original question.xlsx']:
   p=self.root/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,p)
 def test_sequential_retry_resume_and_version_isolation(self):
  dirs={v:nim.prepare(self.root,version=v) for v in ('half_1','half_2')}
  for v,folder in dirs.items():
   source=self.root/'data/prontos/sample_questions'/nim.INPUTS[v][0]
   rows=nim.storage.validate_input(source,'Questions',nim.INPUTS[v][1])
   self.assertEqual(nim.report(folder)['accepted'],0)
   bad=FakeNIM(rows,'invalid');nim.run_pass(folder,client=bad,max_items=1)
   self.assertEqual(len(bad.calls),11);self.assertTrue(all(x['prompt']==rows[0]['prompt'] for x in bad.calls))
   good=FakeNIM(rows);nim.run_pass(folder,client=good,max_items=2)
   self.assertEqual(len(good.calls),2);self.assertEqual(nim.report(folder)['accepted'],2)
   nim.run_pass(folder,client=good,max_items=1);self.assertEqual(good.calls[-1]['prompt'],rows[2]['prompt'])
   state=nim.report(folder);self.assertEqual(state['items'][rows[0]['question ID']]['target'],rows[0]['Original Answer'])
  self.assertNotEqual(dirs['half_1'],dirs['half_2'])
 def test_publication_both_versions(self):
  for v in ('half_1','half_2'):
   folder=nim.prepare(self.root,version=v);state=nim.storage.read_json(folder/'campaign.json');rows=nim._rows(state)
   with self.assertRaises(ValueError):nim.publish(folder)
   for i,row in enumerate(rows):
    q='Novo cenário\n'+row['original question'].split('\n',1)[1]
    rec={'question ID':row['question ID'],'Revalida ID':row['Revalida ID'],'config':state['config'],'attempt':1,'max_tokens':1200,'prompt_sha256':nim.storage.digest(row['prompt'].encode()),'text':json.dumps({'question':q}),'finish_reason':'stop','usage':{'completion_tokens':300}}
    nim.storage.write_json(folder/'attempts'/f'{i:04d}.json',rec)
   path=nim.publish(folder);out=nim.storage.read_table(path)
   self.assertEqual(path.name,f'nemotron-3.5-bolt-e4b_{v}.xlsx');self.assertEqual(len(out),432)
   self.assertEqual([r['correct_answer'] for r in out],[r['Original Answer'] for r in rows])
   self.assertTrue(all(r['model']==nim.BOLT for r in out))
   self.assertEqual(nim.publish(folder),path)
   self.assertEqual(nim.storage.digest((self.root/'data/prontos/sample_questions'/nim.INPUTS[v][0]).read_bytes()),nim.INPUTS[v][1])
 def test_notebook_has_both_versions_and_openai(self):
  nb=json.loads((ROOT/'Build Half Questions.ipynb').read_text());code='\n'.join(''.join(c['source']) for c in nb['cells'] if c['cell_type']=='code')
  for c in nb['cells']:
   if c['cell_type']=='code':compile(''.join(c['source']),'cell','exec')
  self.assertIn("('half_1','half_2')",code);self.assertIn('RUN_NIM=False',code);self.assertIn("PROVIDER=='openai'",code)
if __name__=='__main__':unittest.main()
