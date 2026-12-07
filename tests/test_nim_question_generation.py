import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from src import nim_question_generation as nim

ROOT=Path(__file__).resolve().parents[1]

class FakeNIM:
    api_key='SECRET_TEST_KEY'
    def __init__(self,rows,mode='valid'):
        self.by_prompt={r['prompt']:r for r in rows};self.calls=[];self.mode=mode
    def create_chat_completion(self,**kwargs):
        self.calls.append(kwargs)
        row=self.by_prompt[kwargs['prompt']]
        question='Novo cenário\n'+row['original question'].split('\n',1)[1]
        if self.mode=='invalid':question=question.replace('A) ','A) ALTERADA ',1)
        if self.mode=='error':raise RuntimeError('failure '+self.api_key)
        finish='length' if self.mode=='truncated' else 'stop'
        count=kwargs['max_tokens'] if self.mode=='truncated' else 300
        return SimpleNamespace(id='fake',model=nim.BOLT,choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps({'question':question}),refusal=None),finish_reason=finish)],
            usage=SimpleNamespace(prompt_tokens=200,completion_tokens=count,total_tokens=200+count))

class NIMGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'data/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        for rel in ['data/prontos/sample_questions/New Revalida Prompts.xlsx','data/Teacher Questions/original question.xlsx']:
            p=self.root/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,p)
        self.source=self.root/'data/prontos/sample_questions/New Revalida Prompts.xlsx'
        self.rows=nim.storage.validate_input(self.source,'Questions',nim.INPUT_SHA256)

    def test_initial_results_ignored_and_resume_sequential(self):
        folder=nim.prepare(self.root);client=FakeNIM(self.rows)
        state=nim.report(folder);self.assertEqual(state['accepted'],0);self.assertEqual(len(state['pending']),432)
        nim.run_pass(folder,client=client,max_items=2)
        self.assertEqual(len(client.calls),2)
        self.assertEqual(client.calls[0]['prompt'],self.rows[0]['prompt'])
        self.assertIs(client.calls[0]['enable_thinking'],False)
        self.assertEqual(client.calls[0]['temperature'],0)
        self.assertEqual(nim.prepare(self.root),folder)
        nim.run_pass(folder,client=client,max_items=1)
        self.assertEqual(len(client.calls),3)
        self.assertEqual(client.calls[-1]['prompt'],self.rows[2]['prompt'])
        self.assertEqual(nim.report(folder)['accepted'],3)
        self.assertEqual(nim.storage.digest(self.source.read_bytes()),nim.INPUT_SHA256)

    def test_ten_retries_then_next_pass_retries_only_pending(self):
        folder=nim.prepare(self.root);bad=FakeNIM(self.rows,'invalid')
        nim.run_pass(folder,client=bad,max_items=1)
        self.assertEqual(len(bad.calls),11)
        self.assertEqual(len({c['prompt'] for c in bad.calls}),1)
        item=nim.report(folder)['items'][self.rows[0]['question ID']]
        self.assertTrue(item['state'].startswith('invalid:'));self.assertEqual(item['attempts'],11)
        good=FakeNIM(self.rows);nim.run_pass(folder,client=good,max_items=1)
        self.assertEqual(len(good.calls),1)
        item=nim.report(folder)['items'][self.rows[0]['question ID']]
        self.assertEqual(item['attempts'],12);self.assertEqual(item['state'],'accepted')
        with (folder/'working.csv').open(newline='') as f:work=list(csv.DictReader(f))
        self.assertEqual(work[0]['correct_answer'],dict(zip('ABCD','BCDA'))[self.rows[0]['Original Answer']])
        self.assertTrue(all(r['question ID'] and r['Revalida ID'] for r in work))

    def test_truncation_budget_and_errors_redacted(self):
        folder=nim.prepare(self.root);client=FakeNIM(self.rows,'truncated')
        nim.run_pass(folder,client=client,max_items=1)
        self.assertEqual([c['max_tokens'] for c in client.calls],[1200,1600,2000,2400,2800,3200,3200,3200,3200,3200,3200])
        client=FakeNIM(self.rows,'error');nim.run_pass(folder,client=client,max_items=1)
        self.assertEqual(len(client.calls),11)
        self.assertNotIn(client.api_key,'\n'.join(p.read_text() for p in (folder/'attempts').glob('*.json')))
        with self.assertRaises(ValueError):nim.publish(folder)

    def test_full_publication_without_model_calls(self):
        folder=nim.prepare(self.root);state=nim.storage.read_json(folder/'campaign.json')
        for i,row in enumerate(self.rows):
            question='Novo cenário\n'+row['original question'].split('\n',1)[1]
            a={'question ID':row['question ID'],'Revalida ID':row['Revalida ID'],'config':state['config'],
               'attempt':1,'max_tokens':1200,'prompt_sha256':nim.storage.digest(row['prompt'].encode()),
               'text':json.dumps({'question':question}),'finish_reason':'stop','usage':{'completion_tokens':300}}
            nim.storage.write_json(folder/'attempts'/f'{i:04d}.json',a)
        path=nim.publish(folder);out=nim.storage.read_table(path)
        self.assertEqual(path.name,'nemotron-3.5-bolt-e4b_shift1.xlsx');self.assertEqual(path.parent.name,'nemotron-3.5-bolt-e4b')
        self.assertEqual(len(out),432);self.assertEqual(list(out[0]),nim.storage.PROOF)
        self.assertTrue(all(r['model']==nim.BOLT for r in out))
        self.assertEqual([r['correct_answer'] for r in out],[dict(zip('ABCD','BCDA'))[r['Original Answer']] for r in self.rows])
        sha=nim.storage.digest(path.read_bytes());nim.publish(folder);self.assertEqual(nim.storage.digest(path.read_bytes()),sha)
        client=FakeNIM(self.rows);nim.run_pass(folder,client=client);self.assertEqual(client.calls,[])
        with self.assertRaises(ValueError):nim.prepare(self.root,max_retries=9)

    def test_mutations_blocked(self):
        folder=nim.prepare(self.root)
        nim.storage.atomic(self.source,b'changed')
        with self.assertRaises(ValueError):nim.run_pass(folder,client=FakeNIM(self.rows))

    def test_notebook_guards_batch_calls_by_provider(self):
        nb=json.loads((ROOT/'Build New Questions.ipynb').read_text())
        for cell in nb['cells']:
            if cell['cell_type']=='code':compile(''.join(cell['source']),'cell','exec')
        code='\n'.join(''.join(c['source']) for c in nb['cells'] if c['cell_type']=='code')
        self.assertIn("PROVIDER=='openai'",code)
        self.assertIn('nim.run_pass',code);self.assertIn('RUN_NIM = False',code)
        self.assertNotIn('GEN_TEMPLATE',code)

if __name__=='__main__':unittest.main()
