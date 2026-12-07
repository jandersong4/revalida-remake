import json
import tempfile
from pathlib import Path
from src import local_question_generation as g

ROOT=Path(__file__).resolve().parents[1]
def templates():
 import re
 return [next(b for b in re.findall(r'```text\n(.*?)\n```',(ROOT/'Specs'/f).read_text(),re.S) if key in b) for f,key in [('Spec 1.md','{QUESTAO_ORIGINAL}'),('Spec 3.md','{QUESTION}'),('Spec 5.md','{QUESTION_E}')]]

def test_full_roundtrip():
 gen,ad,e=templates()
 source=ROOT/'data/prontos/sample_questions/New Revalida Prompts.xlsx'
 sha=g.digest(source.read_bytes())
 rows=g.validate_input(source,'Questions',gen,sha)
 assert len(rows)==432
 with tempfile.TemporaryDirectory(dir=ROOT/'data/tmp') as tmp:
  root=Path(tmp); config={'model_id':'test/checkpoint','revision':'test'}
  run,dest=g.prepare(root,root/'Teacher Questions',root/'generation',rows,source,config)
  work,state=g.reconcile(run,rows,config)
  assert all(not r['New Question'] and not r['correct_answer'] for r in work)
  # Inversão da ordem dos arquivos não modifica associação dos itens.
  for i,r in reversed(list(enumerate(rows))):
   q=r['original question'].replace('A)', 'A)',1)
   rec={'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],'prompt_sha256':g.digest(r['prompt'].encode()),'config':config,'attempt':1,'max_tokens':1200,'text':json.dumps({'question':q}),'finish_reason':'stop','output_tokens':100}
   g.write_json(run/'attempts'/f'{i:04d}_01.json',rec)
  out=g.publish(run,dest,rows,config,ad,e)
  a=g.read_table(Path(out['shift1']['path'])); b=g.read_table(Path(out['shift1_e']['path']))
  assert len(a)==len(b)==432
  assert list(a[0])==g.PROOF
  for x,y,r in zip(a,b,rows):
   assert y['question']==x['question']+'\n'+g.E_OPTION
   assert x['correct_answer']==y['correct_answer']==g.TARGET[r['Original Answer']]
   assert x['model']==y['model']=='test/checkpoint'
   assert x['question ID']==r['question ID']
  g.publish(run,dest,rows,config,ad,e)
  g.prepare(root,root/'Teacher Questions',root/'generation',rows,source,config,run)
  try:g.prepare(root,root/'Teacher Questions',root/'generation',rows,source,config)
  except FileExistsError:pass
  else:raise AssertionError('Campanha duplicada permitida')
  assert g.digest(source.read_bytes())==sha

def test_retry_and_parser():
 row={'question ID':'q','Revalida ID':'r','original question':'Caso\nA) um\nB) dois\nC) três\nD) quatro','Original Answer':'A','prompt':'prompt'}
 config={'model_id':'test/model'}
 with tempfile.TemporaryDirectory(dir=ROOT/'data/tmp') as tmp:
  run=Path(tmp);(run/'attempts').mkdir()
  budgets=[]
  def infer(prompt,budget):
   assert prompt=='prompt';budgets.append(budget)
   return {'text':'{}','finish_reason':'length','output_tokens':budget}
  g.run_generation(run,[row],config,infer)
  assert budgets==g.BUDGETS
  g.run_generation(run,[row],config,infer)
  assert budgets==g.BUDGETS
  assert g.read_json(run/'validation.json')['q']['state']=='truncation_exhausted'
 good=json.dumps({'question':row['original question']})
 assert g.validate_output(good,row['original question'])
 for bad in ['extra '+good,good+' extra','{"question":"a","question":"b"}',json.dumps({'question':row['original question'].replace('dois','errado')}),json.dumps({'question':row['original question'],'extra':True})]:
  try:g.validate_output(bad,row['original question'])
  except ValueError:pass
  else:raise AssertionError('Saída inválida aceita')

if __name__=='__main__':
 test_full_roundtrip();test_retry_and_parser();print('Testes concluídos')
