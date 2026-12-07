from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]
old=json.loads((root/'data/provenance/half_nim_20261127/before/Build Half Questions.ipynb').read_text())
cells=[]
def md(s):cells.append({'cell_type':'markdown','metadata':{},'source':s.splitlines(True)})
def code(s):
 compile(s,'cell','exec');cells.append({'cell_type':'code','metadata':{},'source':s.splitlines(True),'execution_count':None,'outputs':[]})
md('''# Build Half Questions — GPT-4.1 ou Nemotron Bolt
Gera `half_1` e `half_2`. O GPT-4.1 mantém seu fluxo Batch. O Nemotron utiliza NVIDIA NIM hospedado, uma questão por vez, com os prompts literais dos XLSX existentes. Cada versão tem campanha independente. Uma passagem tenta cada questão pendente uma vez e até dez retentativas; uma nova passagem pula as aceitas. Os gabaritos são os originais. Revisão clínica pendente.
''')
code('''from pathlib import Path
import json
from time import sleep
from IPython.display import display
from src import nim_question_generation as nim
PROJECT_ROOT=Path.cwd().resolve()
if not (PROJECT_ROOT/'src/half_pilot.py').is_file(): raise RuntimeError('Abra o notebook na raiz do projeto.')
MODEL_ID='nvidia/nemotron-3.5-bolt-e4b'  # @param ["gpt-4.1", "nvidia/nemotron-3.5-bolt-e4b"]
if MODEL_ID not in ('gpt-4.1',nim.BOLT): raise ValueError('Selecione um modelo habilitado.')
PROVIDER='nvidia_nim' if MODEL_ID==nim.BOLT else 'openai'
MAX_RETRIES=10
RESUME_RUN_DIRS={}
RESUME_BATCH_IDS={}
''')
md('## Preparar campanhas sem chamadas aos modelos')
code('''if PROVIDER=='nvidia_nim':
    campaign_dirs={v:nim.prepare(PROJECT_ROOT,model=MODEL_ID,version=v,max_retries=MAX_RETRIES) for v in ('half_1','half_2')}
    for v,folder in campaign_dirs.items():
        state=nim.report(folder)
        print(v,'| aceitas:',state['accepted'],'/',state['total'],'| pendentes:',len(state['pending']),'| prova:',state['destination'])
else:
    from src import generation_pilot as pilot
    from src.half_pilot import FLOWS
    from src.half_batch import batch_id,resume_run,status_run,download_run
    from src.question_batch import TERMINAL
    states={name:pilot.pilot_status(flow,PROJECT_ROOT) for name,flow in FLOWS.items()}
    display([{'versão':name,'itens':state['rows'],'prontos':state['ready'],'pendentes':len(state['pending_ids'])} for name,state in states.items()])
''')
md('## NIM — gerar sequencialmente\nAltere `RUN_NIM=True` para iniciar. Cada versão é processada em ordem, sem chamadas concorrentes. A chave `NVIDIA_NIM_KEY` vem do `.env` ou ambiente. Reexecutar processa somente questões pendentes de cada versão.')
code('''RUN_NIM=False
if PROVIDER=='nvidia_nim' and RUN_NIM:
    for v,folder in campaign_dirs.items():
        print('Iniciando',v,flush=True)
        def progress(qid,item): print(v,qid,'|',item['state'],'| tentativa:',item['attempts'],flush=True)
        print(v,nim.run_pass(folder,on_progress=progress))
else:
    print('Geração NIM não iniciada nesta célula.')
''')
md('## NIM — progresso')
code('''if PROVIDER=='nvidia_nim':
    for v,folder in campaign_dirs.items():
        state=nim.report(folder)
        print(v,'| aceitas:',state['accepted'],'/',state['total'],'| pendentes:',len(state['pending']))
        display({qid:item for qid,item in state['items'].items() if item['state']!='accepted'})
''')
md('## GPT-4.1 — Batch existente\nExecute as células abaixo somente para o fluxo GPT-4.1.')
for index in range(3,9):
 s=''.join(old['cells'][index]['source'])
 code("if PROVIDER=='openai':\n"+''.join('    '+line if line.strip() else line for line in s.splitlines(True)))
md('## Publicar as versões completas\nCada prova NIM é publicada apenas após seus 432 itens serem aceitos estruturalmente. A aceitação não substitui a revisão clínica.')
code('''if PROVIDER=='nvidia_nim':
    for v,folder in campaign_dirs.items():
        state=nim.report(folder)
        if state['pending']:print(v,'| publicação pendente:',len(state['pending']),'questões')
        else:print(v,'| prova:',nim.publish(folder))
else:
    states={name:pilot.pilot_status(flow,PROJECT_ROOT) for name,flow in FLOWS.items()}
    pending={name:len(state['pending_ids']) for name,state in states.items() if state['pending_ids']}
    if pending:print('Itens pendentes por versão:',pending)
    else:
        for name,flow in FLOWS.items():print(name,pilot.build_pilot_exam(flow,PROJECT_ROOT))
''')
for i,c in enumerate(cells):c['id']=f'build-half-providers-{i:02d}'
nb={'nbformat':4,'nbformat_minor':5,'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},'language_info':{'name':'python'}},'cells':cells}
(root/'Build Half Questions.ipynb').write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print('Notebook atualizado:',len(cells),'células')
