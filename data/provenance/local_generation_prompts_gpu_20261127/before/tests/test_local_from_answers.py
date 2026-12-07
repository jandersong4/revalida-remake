"""Offline tests: no checkpoint downloads or inference calls."""
import csv
import json
import re
import tempfile
import unittest
from pathlib import Path
from src import local_from_answers as g

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'data/prontos/sample_questions/From Answers Prompts.xlsx'
SHA = 'fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856'

def template(file, key):
    return next(b for b in re.findall(r'```text\n(.*?)\n```', (ROOT/'Specs'/file).read_text(), re.S) if key in b)

GEN = template('Spec 6.md', '{ALTERNATIVAS}')
AD = template('Spec 3.md', '{QUESTION}')

class LocalFromAnswersTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/'data/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {'version':'from_answers','model_id':'test/checkpoint','revision':'commit','temperature':0,'budgets':g.BUDGETS}
        self.rows = []
        for i, key in enumerate('ABCD'):
            original = f'ENUNCIADO_SECRETO_{i}\nA) *Manter*\nB) dois\ncom quebra\nC) três\nD) quatro'
            self.rows.append({'question ID':f'q{i}','Revalida ID':'2025','original question':original,
                              'Original Answer':key,'prompt':g.build_prompt(original,key,GEN)})
        self.source = self.root/'input.xlsx'
        g.write_table(self.source,g.FIELDS,self.rows)

    def prepare(self, rows=None, source=None, resume=None, config=None):
        return g.prepare(self.root,self.root/'Teacher Questions',self.root/'generation',rows or self.rows,source or self.source,config or self.config,resume)

    def record(self, run, row, index=0, attempt=1, budget=1200, **overrides):
        question = 'Novo cenário\n'+row['original question'].split('\n',1)[1]
        record = {'version':'from_answers','question ID':row['question ID'],'Revalida ID':row['Revalida ID'],
                  'prompt_sha256':g.digest(row['prompt'].encode()),'config':self.config,'attempt':attempt,
                  'max_tokens':budget,'input_tokens':100,'output_tokens':100,'finish_reason':'stop',
                  'text':json.dumps({'question':question},ensure_ascii=False)}
        record.update(overrides)
        g.write_json(run/'attempts'/f'{index:04d}_{attempt:02d}.json',record)
        return question

    def test_input_432_and_no_stem(self):
        rows = g.validate_input(SOURCE,'Questions',GEN,SHA)
        self.assertEqual(len(rows),432)
        self.assertTrue(all('New Question' not in r for r in rows))
        for r in self.rows:
            self.assertNotIn('ENUNCIADO_SECRETO',r['prompt'])
            self.assertIn('B) dois\ncom quebra',r['prompt'])
            self.assertNotIn('*Manter*',r['prompt'])
            self.assertIn(f'gabarito original é {r["Original Answer"]}',r['prompt'])
        with self.assertRaises(ValueError):
            g.validate_input(ROOT/'data/prontos/From Answers Prompts.xlsx','Questions',GEN,SHA)
        with self.assertRaises(ValueError):
            g.validate_input(ROOT/'data/prontos/sample_questions/New Revalida Prompts.xlsx','Questions',GEN,SHA)

    def test_other_version_and_collision(self):
        dest=self.root/'Teacher Questions/checkpoint';dest.mkdir(parents=True)
        g.write_json(dest/'model_identity.json',{'model_id':'test/checkpoint'})
        g.atomic(dest/'checkpoint_shift1.xlsx',b'old shift')
        old=self.root/'generation/checkpoint/legacy/manifest.json'
        g.write_json(old,{'old':'untouched'})
        run,_=self.prepare()
        self.assertEqual(run.parent.name,'from_answers')
        self.assertEqual((dest/'checkpoint_shift1.xlsx').read_bytes(),b'old shift')
        self.assertEqual(g.read_json(old),{'old':'untouched'})
        with self.assertRaises(FileExistsError):self.prepare()
        with self.assertRaises(ValueError):self.prepare(config={**self.config,'model_id':'other/checkpoint'})
        self.prepare(resume=run)
        with self.assertRaises(ValueError):self.prepare(resume=run,config={**self.config,'revision':'new'})

    def test_retry_budget_stop_exact_and_resume(self):
        run,_=self.prepare()
        self.record(run,self.rows[0],finish_reason='stop',output_tokens=1200)
        work,report=g.reconcile(run,self.rows,self.config)
        self.assertEqual(report['q0']['state'],'truncated')
        calls=[]
        def infer(prompt,budget):
            calls.append((prompt,budget))
            return {'text':'{}','finish_reason':'length','output_tokens':budget,'input_tokens':100}
        # Other rows stay structurally invalid and are not retried.
        for i,r in enumerate(self.rows[1:],1):self.record(run,r,index=i,text='{}')
        g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual([b for _,b in calls],g.BUDGETS[1:])
        self.assertTrue(all(p==self.rows[0]['prompt'] for p,_ in calls))
        g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual(len(calls),5)
        self.assertEqual(g.read_json(run/'validation.json')['q0']['state'],'truncation_exhausted')
        with (run/'working.csv').open(newline='') as f:
            rows=list(csv.DictReader(f))
        self.assertTrue(all(r['question ID'] and r['Revalida ID'] for r in rows))
        self.assertTrue(all(not r['New Question'] and not r['correct_answer'] for r in rows))

    def test_infrastructure_retry_preserves_budget(self):
        run,_=self.prepare()
        for i,r in enumerate(self.rows[1:],1):self.record(run,r,index=i,text='{}')
        def error(prompt,budget):raise RuntimeError('fake runtime error')
        with self.assertRaises(RuntimeError):g.run_generation(run,self.rows,self.config,error)
        seen=[]
        def infer(prompt,budget):
            seen.append(budget)
            return {'text':json.dumps({'question':self.rows[0]['original question']}),
                    'finish_reason':'stop','output_tokens':100,'input_tokens':100}
        g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual(seen,[1200])
        work,report=g.reconcile(run,self.rows,self.config)
        self.assertEqual(report['q0']['attempts'],2)
        self.assertEqual(work[0]['correct_answer'],'A')

    def test_strict_parser_and_no_repairs(self):
        original=self.rows[0]['original question']
        good=json.dumps({'question':original})
        for text in ['extra'+good,good+'extra','{"question":"x","question":"y"}',
                     json.dumps({'question':original,'answer':'A'}),
                     json.dumps({'question':original.replace('Manter','Mantenha')}),
                     json.dumps({'question':original+'\nE) Outra'}),json.dumps({'question':None})]:
            with self.subTest(text=text):
                with self.assertRaises((ValueError,TypeError)):g.validate_output(text,original)
        run,_=self.prepare()
        self.record(run,self.rows[0],text=json.dumps({'question':original.replace('Manter','Mantenha')}))
        for i,r in enumerate(self.rows[1:],1):self.record(run,r,index=i,output_tokens=None)
        def forbidden(*args):raise AssertionError('Não deve reenviar falha de formato')
        report=g.run_generation(run,self.rows,self.config,forbidden)
        self.assertTrue(report['q0']['state'].startswith('invalid:'))
        self.assertEqual(report['q1']['state'],'instrumentation_error')

    def test_tampering_and_duplicate_attempts(self):
        run,_=self.prepare()
        self.record(run,self.rows[0])
        g.atomic(run/'attempts/duplicate.json',(run/'attempts/0000_01.json').read_bytes())
        with self.assertRaises(ValueError):g.reconcile(run,self.rows,self.config)
        (run/'attempts/duplicate.json').unlink()
        self.record(run,self.rows[0],**{'question ID':'unknown'})
        with self.assertRaises(ValueError):g.reconcile(run,self.rows,self.config)

    def test_unchanged_input_before_inference(self):
        run,_=self.prepare()
        g.atomic(self.source,b'changed')
        with self.assertRaises(ValueError):g.run_generation(run,self.rows,self.config,lambda *a:None)

    def test_full_publication_and_recovery(self):
        rows=g.validate_input(SOURCE,'Questions',GEN,SHA)
        g.atomic(self.source,SOURCE.read_bytes())
        run,dest=self.prepare(rows=rows)
        work,_=g.reconcile(run,rows,self.config)
        self.assertTrue(all(not r['New Question'] for r in work))
        with self.assertRaises(ValueError):g.publish(run,dest,rows,self.config,AD)
        expected=[]
        for i,r in reversed(list(enumerate(rows))):
            self.record(run,r,index=i)
        work,_=g.reconcile(run,rows,self.config)
        published=g.publish(run,dest,rows,self.config,AD)
        path=Path(published['path']);actual=g.read_table(path)
        self.assertEqual(len(actual),432)
        self.assertEqual(list(actual[0]),g.PROOF)
        for a,w,r in zip(actual,work,rows):
            self.assertEqual(a['question'],w['New Question'])
            self.assertEqual(a['correct_answer'],r['Original Answer'])
            self.assertEqual(a['prompt'],AD.replace('{QUESTION}',a['question']))
            self.assertEqual(a['model'],self.config['model_id'])
            self.assertEqual((a['question ID'],a['Revalida ID']),(r['question ID'],r['Revalida ID']))
        self.assertTrue(any('*' in r['question'] for r in actual))
        self.assertEqual(list(dest.glob('*.xlsx')),[path])
        sha=g.digest(path.read_bytes())
        (run/'publication.json').unlink()  # interrupted between XLSX and provenance
        g.publish(run,dest,rows,self.config,AD)
        self.assertEqual(g.digest(path.read_bytes()),sha)
        with self.assertRaises(FileExistsError):self.prepare(rows=rows)
        self.assertEqual(g.digest(SOURCE.read_bytes()),SHA)
        actual[0]['correct_answer']='E'
        g.write_table(path,g.PROOF,actual)
        with self.assertRaises(FileExistsError):g.publish(run,dest,rows,self.config,AD)

    def test_embedded_notebook(self):
        nb=json.loads((ROOT/'Build From Answers Local.ipynb').read_text())
        sources=[''.join(c['source']) for c in nb['cells'] if c['cell_type']=='code']
        self.assertIn((ROOT/'src/local_from_answers.py').read_text(),sources)
        scope={}
        for s in sources:
            compile(s,'cell','exec')
            if s.startswith('GEN_TEMPLATE = '):exec(s,scope)
        self.assertEqual(scope['GEN_TEMPLATE'],GEN)
        self.assertEqual(scope['AD_TEMPLATE'],AD)
        self.assertEqual(scope['EXPECTED_HASH'],SHA)
        self.assertFalse(any('from src' in s or 'E_TEMPLATE' in s or 'TARGET' in s for s in sources))
        self.assertTrue(all(c.get('outputs',[])==[] for c in nb['cells']))

    def test_notebook_infer_sends_only_literal_prompt(self):
        import ast
        from types import SimpleNamespace
        nb=json.loads((ROOT/'Build From Answers Local.ipynb').read_text())
        source=next(''.join(c['source']) for c in nb['cells']
                    if c['cell_type']=='code' and 'def infer(prompt, budget):' in ''.join(c['source']))
        node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='infer')
        calls=[]
        class Engine:
            def chat(self,messages,params,**kwargs):
                calls.append((messages,params,kwargs))
                return [SimpleNamespace(prompt_token_ids=[1]*50,outputs=[SimpleNamespace(
                    text='{}',finish_reason='stop',token_ids=[1]*10)])]
        scope={'engine':Engine(),'SamplingParams':lambda **kwargs:kwargs,
               'StructuredOutputsParams':lambda **kwargs:kwargs,'SCHEMA':g.SCHEMA,
               'config':{'seed':0,'chat_template_options':{}},'SEED':999,'CHAT_TEMPLATE_OPTIONS':{'unexpected':True}}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'infer','exec'),scope)
        result=scope['infer'](self.rows[0]['prompt'],1600)
        self.assertEqual(calls[0][0],[[{'role':'user','content':self.rows[0]['prompt']}]])
        self.assertNotIn('ENUNCIADO_SECRETO',str(calls[0][0]))
        self.assertEqual(calls[0][1]['temperature'],0)
        self.assertEqual(calls[0][1]['max_tokens'],1600)
        self.assertEqual(calls[0][1]['seed'],0)
        self.assertEqual(calls[0][2]['chat_template_kwargs'],{})
        self.assertEqual(result['input_tokens'],50)
        self.assertEqual(result['output_tokens'],10)

if __name__=='__main__':unittest.main()
