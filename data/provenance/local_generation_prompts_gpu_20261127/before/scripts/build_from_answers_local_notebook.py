import json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
def template(spec,placeholder):
 import re
 return next(b for b in re.findall(r'```text\n(.*?)\n```',(root/'Specs'/spec).read_text(),re.S) if placeholder in b)
cells=[]
def md(s): cells.append(dict(cell_type='markdown',metadata={},source=s.splitlines(True)))
def code(s): cells.append(dict(cell_type='code',metadata={},execution_count=None,outputs=[],source=s.splitlines(True)))
md('''# Build From Answers Local
Gera From Answers com 432 itens: somente alternativas A–D e gabarito original entram no prompt; o enunciado original não é enviado ao modelo. Não há shift nem alternativa E. Escolha um checkpoint Hugging Face e um runtime Colab com GPU. A revisão clínica permanece pendente: a aceitação automática verifica estrutura, não confirma o gabarito clínico.

Execute as células em ordem. A instalação pode exigir reiniciar o runtime. Para retomar, copie o caminho da campanha em `RESUME_RUN_DIR` e mantenha a configuração. Erros de formato sem truncamento ficam pendentes para diagnóstico; reexecutar não os gera novamente. Um lock remanescente após desconexão só deve ser removido após confirmar que nenhum runtime continua escrevendo.

A geração começa somente na célula “Gerar”. Publicação requer os 432 itens aceitos. Os resultados antigos do GPT-4.1 no insumo são ignorados. Este notebook não modifica o notebook de respostas: ele ainda precisará ser adaptado para selecionar provas de outros geradores.
''')
code('''from pathlib import Path
import os
PROJECT_ROOT = Path('/content/drive/MyDrive/revalida-remake')
INPUT_PATH = PROJECT_ROOT / 'prontos/sample_questions/From Answers Prompts.xlsx'
INPUT_SHEET = 'Questions'
TEACHER_ROOT = PROJECT_ROOT / 'Teacher Questions'
GENERATION_ROOT = PROJECT_ROOT / 'generation'
MODEL_ID = ''  # @param {type:"string"}
MODEL_REVISION = None
RESUME_RUN_DIR = None  # Caminho exibido ao preparar a campanha
# Declare o perfil antes da campanha. Sem troca automática de quantização/checkpoint.
DTYPE = 'auto'
QUANTIZATION = None
GPU_MEMORY_UTILIZATION = 0.90
MAX_MODEL_LEN = None  # None usa o contexto declarado pelo checkpoint
CHAT_TEMPLATE_OPTIONS = {}
SEED = 0
VERSION = 'from_answers'
os.environ['VLLM_ENABLE_V1_MULTIPROCESSING'] = '0'
''')
md('## Dependências')
code('''import subprocess, sys
check = subprocess.run([sys.executable, '-c', 'from vllm import LLM, SamplingParams; from vllm.sampling_params import StructuredOutputsParams; import openpyxl, huggingface_hub, transformers'], capture_output=True, text=True)
if check.returncode:
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--upgrade', 'vllm', 'openpyxl', 'huggingface_hub', 'transformers'], check=True)
    raise RuntimeError('Dependências instaladas. Reinicie o runtime e execute desde o início.')
print('Dependências disponíveis.')
''')
md('## Montar o Drive')
code('''if str(PROJECT_ROOT).startswith('/content/drive/'):
    from google.colab import drive
    drive.mount('/content/drive')
if not PROJECT_ROOT.is_dir():
    raise FileNotFoundError(PROJECT_ROOT)
# O Hub também lê HF_TOKEN do ambiente. Nunca imprimir o token.
try:
    from google.colab import userdata
    token = userdata.get('HF_TOKEN')
    if token: os.environ['HF_TOKEN'] = token
except Exception:
    pass
''')
md('## Funções e templates incorporados')
module_source = (root/'src/local_from_answers.py').read_text()
code(module_source)
import hashlib
code('IMPLEMENTATION_SHA256 = ' + repr(hashlib.sha256(module_source.encode()).hexdigest()) + '\n')
code('GEN_TEMPLATE = '+repr(template('Spec 6.md','{ALTERNATIVAS}'))+'\nAD_TEMPLATE = '+repr(template('Spec 3.md','{QUESTION}'))+'\nEXPECTED_HASH = "fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856"\n')
md('## Validar os 432 prompts')
code('''rows = validate_input(INPUT_PATH, INPUT_SHEET, GEN_TEMPLATE, EXPECTED_HASH)
print(f'{len(rows)} itens validados. Campos GPT-4.1 ignorados. Temperatura 0; orçamentos: {BUDGETS}')
''')
md('## Resolver checkpoint e conferir contexto antes dos pesos')
code('''if not MODEL_ID or '/' not in MODEL_ID:
    raise ValueError('Preencha MODEL_ID com organização/checkpoint.')
import torch
from huggingface_hub import HfApi
from transformers import AutoTokenizer, AutoConfig
from importlib.metadata import version
if not torch.cuda.is_available():
    raise RuntimeError('Selecione runtime com GPU CUDA.')
revision = HfApi().model_info(MODEL_ID, revision=MODEL_REVISION).sha
if not revision: raise RuntimeError('Commit do checkpoint não resolvido')
tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=revision)
hf_config = AutoConfig.from_pretrained(MODEL_ID, revision=revision)
context = MAX_MODEL_LEN or getattr(getattr(hf_config, 'text_config', hf_config), 'max_position_embeddings', None)
if not context: raise ValueError('Declare MAX_MODEL_LEN conforme o checkpoint.')
def encode(prompt):
    return tokenizer.apply_chat_template([{'role':'user','content':prompt}], tokenize=True, add_generation_prompt=True, **CHAT_TEMPLATE_OPTIONS)
lengths = {r['question ID']:len(encode(r['prompt'])) for r in rows}
exceeded = {k:v for k,v in lengths.items() if v+BUDGETS[-1]>context}
if exceeded: raise ValueError(f'Contexto insuficiente para saída de 3200 tokens: {exceeded}')
config = {'version':VERSION,'model_id':MODEL_ID,'revision':revision,'dtype':DTYPE,'quantization':QUANTIZATION,
          'gpu':torch.cuda.get_device_name(0),'gpu_memory_utilization':GPU_MEMORY_UTILIZATION,
          'max_model_len':context,'chat_template_options':CHAT_TEMPLATE_OPTIONS,'seed':SEED,'generation_config':'vllm',
          'temperature':0,'budgets':BUDGETS,'structured_output':SCHEMA,'group_size':1,
          'packages':{p:version(p) for p in ['vllm','transformers','huggingface_hub','torch','openpyxl']},
          'template_sha256':digest((GEN_TEMPLATE+AD_TEMPLATE).encode()),'prompt_lengths':lengths, 'implementation_sha256':IMPLEMENTATION_SHA256}
print({k:config[k] for k in ['model_id','revision','gpu','dtype','quantization','max_model_len']})
print('VRAM livre/total em GiB:', tuple(round(x/2**30,2) for x in torch.cuda.mem_get_info()))
''')
md('## Preparar ou retomar a campanha')
code('''run_dir, destination = prepare(PROJECT_ROOT, TEACHER_ROOT, GENERATION_ROOT, rows, INPUT_PATH, config, RESUME_RUN_DIR)
print('Campanha (guarde para retomada):', run_dir)
print('Destino:', destination)
_, states = reconcile(run_dir, rows, config)
from collections import Counter
print(Counter(r['state'] for r in states.values()))
''')
md('## Carregar o modelo')
code('''from vllm import LLM, SamplingParams
from vllm.sampling_params import StructuredOutputsParams
# Valida a interface estruturada antes de carregar pesos; sem fallback livre.
SamplingParams(temperature=0, max_tokens=BUDGETS[0], structured_outputs=StructuredOutputsParams(json=SCHEMA))
engine = LLM(model=config['model_id'], revision=config['revision'], tokenizer_revision=config['revision'],
             dtype=config['dtype'], quantization=config['quantization'],
             gpu_memory_utilization=config['gpu_memory_utilization'], max_model_len=config['max_model_len'],
             tensor_parallel_size=1, seed=config['seed'], generation_config=config['generation_config'])
def infer(prompt, budget):
    params = SamplingParams(temperature=0, max_tokens=budget, seed=config['seed'],
                           structured_outputs=StructuredOutputsParams(json=SCHEMA))
    # Uma solicitação por vez: associação explícita ao ID pelo coordenador.
    outputs = engine.chat([[{'role':'user','content':prompt}]], params,
                          chat_template_kwargs=config['chat_template_options'], use_tqdm=False)
    if len(outputs)!=1 or len(outputs[0].outputs)!=1:
        raise ValueError('Quantidade inesperada de saídas')
    request=outputs[0]; choice=request.outputs[0]
    return {'text':choice.text, 'finish_reason':choice.finish_reason,
            'output_tokens':len(choice.token_ids), 'input_tokens':len(request.prompt_token_ids)}
''')
md('## Gerar — execute explicitamente\nRevisão clínica pendente. Nenhum resultado estrutural implica validação médica. Até cinco retentativas somente após atingir o limite.')
code('states = run_generation(run_dir, rows, config, infer)\n')
md('## Resumo e pendências')
code('''work, states = reconcile(run_dir, rows, config)
print(Counter(r['state'] for r in states.values()))
print({qid:s for qid,s in states.items() if s['state']!='accepted'})
print('Revisão clínica: pendente. Trabalho:', run_dir/'working.xlsx')
''')
md('## Publicar a prova From Answers\nExige os 432 itens aceitos. Preserva o gabarito original e o texto gerado. Não executa modelos respondentes.')
code('''published = publish(run_dir, destination, rows, config, AD_TEMPLATE)
print(published)
print('Revisão clínica pendente; model identifica o gerador, não o respondente.')
''')
nb={'nbformat':4,'nbformat_minor':5,'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},'language_info':{'name':'python'},'colab':{'name':'Build From Answers Local.ipynb'}},'cells':cells}
for i,c in enumerate(cells):
 c['id']=f'from-answers-local-{i:02d}'
 if c['cell_type']=='code': compile(''.join(c['source']),f'cell-{i}','exec')
(root/'Build From Answers Local.ipynb').write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print('Notebook autossuficiente criado:',len(cells),'células')
