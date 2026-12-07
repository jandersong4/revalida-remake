import csv
import json
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class GenerationCases(unittest.TestCase):
    version=None
    module=None

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'data/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.g=self.module
        self.rows=[]
        for i,key in enumerate('ABCD'):
            self.rows.append({'question ID':f'q{i}','Revalida ID':'2025',
                'original question':f'SECRET_STEM_{i}\nA) *Manter*\nB) dois\ncontinuação\nC) três\nD) quatro',
                'Original Answer':key,'prompt':f'  Literal XLSX cell {i}\n{key}\n{{braces}}\u00a0 '})
        self.input=self.root/'input.xlsx'
        self.g.write_table(self.input,self.g.FIELDS,self.rows)
        self.config={'version':self.version,'model_id':'test/checkpoint','revision':'commit','seed':0,
            'temperature':0,'group_size':2,'gpu_profile':'test','chat_template_options':{}}

    def prepare(self,rows=None):
        return self.g.prepare(self.root,self.root/'Teacher Questions',self.root/'generation',
                              rows or self.rows,self.input,self.config)

    def infer(self,jobs):
        # Return in reverse order to exercise explicit reconciliation by ID.
        answers=[]
        for j in jobs:
            row=next(r for r in self.rows if r['question ID']==j['question ID'])
            question='Novo cenário\n'+row['original question'].split('\n',1)[1]
            answers.append({'question ID':j['question ID'],'Revalida ID':j['Revalida ID'],
                'text':json.dumps({'question':question}), 'finish_reason':'stop','input_tokens':50,'output_tokens':100})
        return list(reversed(answers))

    def test_literal_prompts_and_gold(self):
        run,_=self.prepare();seen=[]
        def infer(jobs):
            seen.extend(j['prompt'] for j in jobs)
            return self.infer(jobs)
        self.g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual(seen,[r['prompt'] for r in self.rows])
        work,state=self.g.reconcile(run,self.rows,self.config)
        keys='BCDA' if self.version=='shift1' else 'ABCD'
        self.assertEqual([r['correct_answer'] for r in work],list(keys))
        self.g.run_generation(run,self.rows,self.config,lambda jobs:self.fail('Accepted IDs repeated'))
        self.assertTrue(all(s['state']=='accepted' for s in state.values()))

    def test_retry_rounds_and_resume(self):
        run,_=self.prepare();seen=[]
        def infer(jobs):
            seen.append([(j['question ID'],j['max_tokens']) for j in jobs])
            out=self.infer(jobs)
            for r in out:
                j=next(j for j in jobs if j['question ID']==r['question ID'])
                if r['question ID']=='q0':
                    r.update(finish_reason='stop',output_tokens=j['max_tokens'])
            return out
        self.g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual([budget for batch in seen for qid,budget in batch if qid=='q0'],self.g.BUDGETS)
        self.assertEqual(sum(qid=='q1' for b in seen for qid,_ in b),1)
        self.g.run_generation(run,self.rows,self.config,infer)
        self.assertEqual(len(seen),7)
        report=self.g.read_json(run/'validation.json')
        self.assertEqual(report['q0']['state'],'truncation_exhausted')
        with (run/'working.csv').open(newline='') as f: data=list(csv.DictReader(f))
        self.assertEqual(data[0]['correct_answer'],'')
        self.assertTrue(all(r['question ID'] and r['Revalida ID'] for r in data))

    def test_invalid_not_corrected_and_infrastructure_recovery(self):
        run,_=self.prepare();calls=[]
        def invalid(jobs):
            calls.append(jobs);out=self.infer(jobs)
            for r in out:
                if r['question ID']=='q0':r['text']=r['text'].replace('Manter','Mantenha')
            return out
        self.g.run_generation(run,self.rows,self.config,invalid)
        self.g.run_generation(run,self.rows,self.config,lambda jobs:self.fail('Invalid item retried'))
        self.assertEqual(len(calls),2)
        self.assertTrue(self.g.read_json(run/'validation.json')['q0']['state'].startswith('invalid:'))

    def test_identity_and_input_integrity(self):
        run,dest=self.prepare()
        with self.assertRaises(FileExistsError):self.prepare()
        changed={**self.config,'model_id':'other/checkpoint'}
        with self.assertRaises(ValueError):
            self.g.prepare(self.root,self.root/'Teacher Questions',self.root/'generation',self.rows,self.input,changed)
        self.g.atomic(self.input,b'changed input')
        with self.assertRaises(ValueError):self.g.run_generation(run,self.rows,self.config,self.infer)

    def test_batch_failures_are_persisted(self):
        run,_=self.prepare()
        def unknown(jobs):
            out=self.infer(jobs);out[0]['question ID']='unknown';return out
        with self.assertRaises(RuntimeError):self.g.run_generation(run,self.rows,self.config,unknown)
        self.assertEqual(len(list((run/'attempts').glob('*.json'))),2)
        state=self.g.run_generation(run,self.rows,self.config,self.infer)
        self.assertEqual(state['q0']['attempts'],2)
        self.assertEqual(state['q0']['budget_index'],0)
        self.assertTrue(all(s['state']=='accepted' for s in state.values()))

    def test_parser(self):
        original=self.rows[0]['original question'];good=json.dumps({'question':original})
        for bad in ['text'+good,good+'text','{"question":"a","question":"b"}',
                    json.dumps({'question':original,'answer':'A'}),json.dumps({'question':original+'\nE) x'})]:
            with self.assertRaises((ValueError,TypeError)):self.g.validate_output(bad,original)

    def test_complete_432_publication_uses_source_response_prompts(self):
        source=ROOT/'data/prontos/sample_questions'/('New Revalida Prompts.xlsx' if self.version=='shift1' else 'From Answers Prompts.xlsx')
        sha=self.g.digest(source.read_bytes())
        self.rows=self.g.validate_input(source,'Questions',sha)
        self.g.atomic(self.input,source.read_bytes())
        refs={}
        for key,filename in [('original','original question.xlsx'),('original_e','original question_E.xlsx')]:
            if key=='original_e' and self.version!='shift1':continue
            path=self.root/filename;self.g.atomic(path,(ROOT/'data/Teacher Questions'/filename).read_bytes())
            refs[key]={'path':str(path),'sha256':self.g.digest(path.read_bytes())}
            self.g.reference_rows(path,self.rows,e=key=='original_e')
        self.config['response_sources']=refs
        run,dest=self.prepare(self.rows)
        with self.assertRaises(ValueError):self.g.publish(run,dest,self.rows,self.config)
        # Synthetic accepted records, reverse file creation order.
        for index,row in reversed(list(enumerate(self.rows))):
            output=self.infer([{'question ID':row['question ID'],'Revalida ID':row['Revalida ID']}])[0]
            rec={**output,'version':self.version,'prompt_sha256':self.g.digest(row['prompt'].encode()),
                 'config':self.config,'attempt':1,'max_tokens':1200}
            self.g.write_json(run/'attempts'/f'{index:04d}_01.json',rec)
        published=self.g.publish(run,dest,self.rows,self.config)
        versions=['shift1','shift1_e'] if self.version=='shift1' else ['from_answers']
        for v in versions:
            output=self.g.read_table(Path(published[v]['path']))
            reference=self.g.read_table(Path(refs['original_e' if v.endswith('_e') else 'original']['path']))
            self.assertEqual(len(output),432);self.assertEqual(list(output[0]),self.g.PROOF)
            for o,r,ref in zip(output,self.rows,reference):
                self.assertEqual(o['prompt'],ref['prompt'].replace(ref['question'],o['question'],1))
                self.assertEqual(o['correct_answer'],dict(zip('ABCD','BCDA'))[r['Original Answer']] if self.version=='shift1' else r['Original Answer'])
                self.assertEqual(o['model'],'test/checkpoint')
        if self.version=='shift1':
            a=self.g.read_table(Path(published['shift1']['path']));b=self.g.read_table(Path(published['shift1_e']['path']))
            self.assertTrue(all(y['question']==x['question']+'\n'+self.g.E_OPTION for x,y in zip(a,b)))
        hashes={v:self.g.digest(Path(published[v]['path']).read_bytes()) for v in versions}
        (run/'publication.json').unlink()
        self.g.publish(run,dest,self.rows,self.config)
        self.assertEqual(hashes,{v:self.g.digest(Path(published[v]['path']).read_bytes()) for v in versions})
        self.assertEqual(self.g.digest(source.read_bytes()),sha)

    def test_notebook_no_embedded_prompts(self):
        file='Build New Question Local.ipynb' if self.version=='shift1' else 'Build From Answers Local.ipynb'
        nb=json.loads((ROOT/file).read_text())
        all_code='\n'.join(''.join(c['source']) for c in nb['cells'] if c['cell_type']=='code')
        for text in ['GEN_TEMPLATE','AD_TEMPLATE','E_TEMPLATE','def build_prompt','Você é um especialista','Responda à seguinte questão','Crie um novo enunciado']:
            self.assertNotIn(text,all_code)
        for cell in nb['cells']:
            if cell['cell_type']=='code':compile(''.join(cell['source']),'cell','exec')
        self.assertIn('GPU_PROFILE =',all_code)
