"""Repository notebook: preserve OpenAI Batch and add sequential hosted NIM."""
from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]
cells=[]
def md(s):cells.append({'cell_type':'markdown','metadata':{},'source':s.splitlines(True)})
def code(s):
 compile(s,'cell','exec')
 cells.append({'cell_type':'code','metadata':{},'source':s.splitlines(True),'execution_count':None,'outputs':[]})
md('''# Build From Answers — GPT-4.1 ou Nemotron Bolt
Escolha o gerador em `MODEL_ID`. O GPT-4.1 mantém o fluxo OpenAI Batch existente. O Nemotron Bolt usa a API hospedada NVIDIA NIM, **uma questão por vez**, sem Batch e sem GPU local.

O NIM envia literalmente a coluna `prompt` de `data/prontos/sample_questions/From Answers Prompts.xlsx`. Resultados antigos do GPT-4.1 nessa planilha são ignorados. Cada questão pendente tem uma tentativa inicial e até dez retentativas por passagem. Novas passagens pulam os itens aceitos, preservam todas as tentativas e retomam somente pendentes. Não há correção automática de alternativas. Revisão clínica pendente.

O gerador recebe somente alternativas A–D e o gabarito original por meio do prompt do XLSX; o enunciado original não é enviado. O gabarito permanece a letra original, sem shift. O JSON de geração contém somente `question`. A prova final guarda o gerador em `model`. Sua qualidade clínica ainda precisa de revisão independente.
''')
code('''from pathlib import Path
import json
from time import sleep
from IPython.display import display
from src import nim_question_generation as nim

PROJECT_ROOT = Path.cwd().resolve()
if not (PROJECT_ROOT/'src/nim_question_generation.py').is_file():
    raise RuntimeError('Abra este notebook na raiz do repositório.')
MODEL_ID = 'nvidia/nemotron-3.5-bolt-e4b'  # @param ["gpt-4.1", "nvidia/nemotron-3.5-bolt-e4b"]
MODELS = {'gpt-4.1':'openai', 'nvidia/nemotron-3.5-bolt-e4b':'nvidia_nim'}
if MODEL_ID not in MODELS: raise ValueError('Escolha um dos dois modelos habilitados.')
PROVIDER = MODELS[MODEL_ID]
MAX_RETRIES = 10  # Dez retentativas além da inicial; somente para o NIM.
RESUME_RUN_DIR = None  # GPT: caminho de tentativa Batch, se necessário.
RESUME_BATCH_ID = None  # GPT: recuperar um ID remoto já criado.
''')
md('## Preparar sem chamadas aos modelos')
code('''if PROVIDER=='nvidia_nim':
    campaign_dir=nim.prepare(PROJECT_ROOT,model=MODEL_ID,max_retries=MAX_RETRIES,version="from_answers")
    state=nim.report(campaign_dir)
    saved=json.loads((campaign_dir/'campaign.json').read_text())
    print('Perfil efetivo:',saved['config'])
    print('Campanha:',campaign_dir)
    print(f"Aceitas: {state['accepted']}/{state['total']} | pendentes: {len(state['pending'])}")
    print('Prova From Answers:',state['destination'])
else:
    from src.question_batch import TERMINAL,batch_id,resume_run,status_run,download_run
    from src.from_answers_batch import (pilot_paths,pilot_status,prepare_pilot_run,
        submit_pilot_run,merge_pilot_run,build_pilot_exam)
    INPUT_PATH,ORIGINAL_XLSX,TEST_XLSX=pilot_paths(PROJECT_ROOT)
    state=pilot_status(PROJECT_ROOT)
    print(f"GPT-4.1 | prontas: {state['ready']}/{state['rows']} | pendentes: {len(state['pending_ids'])}")
    print('Prova:',TEST_XLSX)
''')
md('## NIM — gerar sequencialmente\nA chave `NVIDIA_NIM_KEY` vem do `.env` da raiz ou do ambiente. Para iniciar uma passagem, altere `RUN_NIM=True` e execute esta célula. Reexecutá-la percorre apenas os itens pendentes; os aceitos não são enviados novamente. Erros de acesso/configuração interrompem a execução com os registros preservados.')
code('''RUN_NIM = False
if PROVIDER=='nvidia_nim' and RUN_NIM:
    def progress(qid,item):
        print(qid,'|',item['state'],'| tentativa acumulada:',item['attempts'],flush=True)
    summary=nim.run_pass(campaign_dir,on_progress=progress)
    print(summary)
else:
    print('Geração NIM não iniciada nesta célula.')
''')
md('## NIM — conferir progresso e pendências')
code('''if PROVIDER=='nvidia_nim':
    state=nim.report(campaign_dir)
    print(f"Aceitas: {state['accepted']}/{state['total']}")
    display({qid:item for qid,item in state['items'].items() if item['state']!='accepted'})
    print('Trabalho:',campaign_dir/'working.xlsx')
''')
md('## GPT-4.1 — preparar ou retomar Batch\nAs próximas células de Batch são executadas somente ao selecionar GPT-4.1. O resultado histórico não é atribuído ao Nemotron.')
code('''if PROVIDER=='openai':
    if RESUME_BATCH_ID and RESUME_RUN_DIR is None:
        raise ValueError('Informe RESUME_RUN_DIR junto com RESUME_BATCH_ID.')
    run_dir=prepare_pilot_run(PROJECT_ROOT,resume_run_dir=RESUME_RUN_DIR)
    print('Tentativa Batch:',run_dir or 'todos os itens já preenchidos')
''')
md('## GPT-4.1 — envio explícito')
code('''if PROVIDER=='openai' and run_dir is not None:
    if RESUME_BATCH_ID: print('Batch recuperado:',resume_run(run_dir,RESUME_BATCH_ID))
    else: print('Batch:',submit_pilot_run(PROJECT_ROOT,run_dir))
''')
md('## GPT-4.1 — acompanhamento')
code('''if PROVIDER=='openai' and run_dir is not None:
    while True:
        batch_state=status_run(run_dir)
        print(batch_state['status'],batch_state['request_counts'])
        if batch_state['status'] in TERMINAL:break
        sleep(10)
''')
md('## GPT-4.1 — recuperação e reconciliação')
code('''if PROVIDER=='openai' and run_dir is not None:
    downloaded=download_run(run_dir)
    review=merge_pilot_run(PROJECT_ROOT,run_dir)
    print('Aceitas:',len(review['accepted']))
    display(review['failed'])
''')
md('## GPT-4.1 — reenvio seletivo opcional')
code('''PREVIOUS_RUN_DIR = None
if PROVIDER=='openai' and PREVIOUS_RUN_DIR is not None:
    run_dir=prepare_pilot_run(PROJECT_ROOT,retry_of=PREVIOUS_RUN_DIR)
    RESUME_BATCH_ID=None
    print('Novo lote pendente:',run_dir)
''')
md('## Publicar a prova From Answers completa\nA publicação só ocorre com os 432 itens aceitos. O NIM publica um único XLSX From Answers em sua pasta canônica; não produz respostas de avaliação nem uma versão E nesta etapa.')
code('''if PROVIDER=='nvidia_nim':
    state=nim.report(campaign_dir)
    if state['pending']:print('Publicação pendente:',len(state['pending']),'questões')
    else:print('Prova publicada:',nim.publish(campaign_dir))
else:
    state=pilot_status(PROJECT_ROOT)
    if state['pending_ids']:print('Publicação pendente:',len(state['pending_ids']),'questões')
    else:print('Prova GPT-4.1 consolidada:',build_pilot_exam(PROJECT_ROOT))
''')
for i,c in enumerate(cells):c['id']=f'build-from-answers-providers-{i:02d}'
nb={'nbformat':4,'nbformat_minor':5,'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},'language_info':{'name':'python'}},'cells':cells}
(root/'Build From Answers.ipynb').write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print('Notebook atualizado:',len(cells),'células')
