"""Build either standalone local generator without embedding prompt instructions."""
import ast
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def build(version):
    shift=version=='shift1'
    title='Build New Question Local' if shift else 'Build From Answers Local'
    input_name='New Revalida Prompts.xlsx' if shift else 'From Answers Prompts.xlsx'
    expected='7d9d55b61ac55edcb9e364cb785ad38bc7e5ffaabb3bcdd3f55239d63fd204a4' if shift else 'fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856'
    source=(ROOT/'src'/('local_question_generation.py' if shift else 'local_from_answers.py')).read_text()
    gpu_source=(ROOT/'src/local_generation_gpu.py').read_text()
    cells=[]
    def md(text):cells.append({'cell_type':'markdown','metadata':{},'source':text.splitlines(True)})
    def code(text):cells.append({'cell_type':'code','metadata':{},'source':text.splitlines(True),'execution_count':None,'outputs':[]})
    md(f'''# {title}
Gera questões dos 432 itens usando **literalmente a coluna `prompt` do XLSX de entrada**. Não contém templates de geração nem reconstrói instruções. A saída do modelo tem somente `question`; a aceitação estrutural não confirma validade clínica.

Selecione MODEL_ID e GPU_PROFILE. Execute dependências, montagem do Drive, validação e configuração antes de carregar os pesos. A seleção de perfil deve corresponder ao acelerador escolhido no menu do Colab. L4, G4 e A100 usam lotes de 4, 32 e 16 itens; T4 usa 1. Os perfis dependem também do checkpoint e não implicam que qualquer modelo caiba em qualquer GPU.

Para retomar, indique RESUME_RUN_DIR com a mesma configuração. Os aceitos são preservados; as cinco retentativas de truncamento não reiniciam. Falhas de conteúdo ficam pendentes, sem reparo automático. Um lock de runtime interrompido só deve ser removido após confirmar que nenhum escritor continua ativo.

Os prompts das provas finais vêm das colunas `prompt` das provas originais existentes: somente o trecho da questão é substituído pelo texto gerado. Não há instruções de resposta escritas neste código. A revisão clínica permanece pendente.
''')
    code(f'''from pathlib import Path
import os
PROJECT_ROOT = Path('/content/drive/MyDrive/revalida-remake')
INPUT_PATH = PROJECT_ROOT / 'prontos/sample_questions/{input_name}'
INPUT_SHEET = 'Questions'
TEACHER_ROOT = PROJECT_ROOT / 'Teacher Questions'
GENERATION_ROOT = PROJECT_ROOT / 'generation'
ORIGINAL_PROOF_PATH = PROJECT_ROOT / 'original question.xlsx'
ORIGINAL_E_PROOF_PATH = PROJECT_ROOT / 'original question_E.xlsx'
MODEL_ID = {('google/gemma-2-9b-it' if shift else '')!r}  # @param {{type:"string"}}
MODEL_REVISION = None
GPU_PROFILE = {('T4' if shift else 'L4')!r}  # @param ["T4", "L4", "G4", "A100"]
RESUME_RUN_DIR = None
MAX_MODEL_LEN = None  # Dimensionado pelo maior prompt + 3200 tokens; sem truncar a entrada.
QUANTIZATION = None  # Sem quantização/offload automático.
DTYPE_OVERRIDE = None  # Opcional, explícito e registrado; não corrige incompatibilidade silenciosamente.
CHAT_TEMPLATE_OPTIONS = {{}}
SEED = 0
EXPECTED_HASH = {expected!r}
os.environ['VLLM_ENABLE_V1_MULTIPROCESSING'] = '0'
''')
    md('## Dependências')
    code('''import subprocess, sys
check = subprocess.run([sys.executable, '-c', 'from vllm import LLM, SamplingParams; from vllm.sampling_params import StructuredOutputsParams; import openpyxl, huggingface_hub, transformers'],capture_output=True,text=True)
if check.returncode:
    print('Instalando dependências de inferência. Aguarde o pip terminar antes de reiniciar.')
    subprocess.run([sys.executable,'-m','pip','install','--upgrade','vllm','openpyxl','huggingface_hub','transformers'],check=True)
    raise RuntimeError('Dependências instaladas. Reinicie o runtime e execute desde o início.')
print('Dependências disponíveis.')
''')
    md('## Montar o Drive')
    code('''if str(PROJECT_ROOT).startswith('/content/drive/'):
    from google.colab import drive
    drive.mount('/content/drive')
if not PROJECT_ROOT.is_dir(): raise FileNotFoundError(PROJECT_ROOT)
try:
    from google.colab import userdata
    token=userdata.get('HF_TOKEN')
    if token: os.environ['HF_TOKEN']=token
except Exception:
    pass
''')
    md('## Funções de persistência, validação e perfis de GPU')
    code(source)
    code(gpu_source)
    code('IMPLEMENTATION_SHA256 = '+repr(hashlib.sha256((source+gpu_source).encode()).hexdigest())+'\n')
    md('## Ler os prompts existentes e as referências de resposta')
    code('''rows=validate_input(INPUT_PATH,INPUT_SHEET,EXPECTED_HASH)
response_sources={'original':{'path':str(ORIGINAL_PROOF_PATH.resolve()),'sha256':digest(ORIGINAL_PROOF_PATH.read_bytes())}}
reference_rows(ORIGINAL_PROOF_PATH,rows)
if VERSION=='shift1':
    reference_rows(ORIGINAL_E_PROOF_PATH,rows,e=True)
    response_sources['original_e']={'path':str(ORIGINAL_E_PROOF_PATH.resolve()),'sha256':digest(ORIGINAL_E_PROOF_PATH.read_bytes())}
print(f'{len(rows)} prompts lidos literalmente do XLSX; geração anterior GPT-4.1 ignorada.')
print('Orçamentos:',BUDGETS,'| temperatura: 0 | revisão clínica pendente')
''')
    md('## Conferir GPU e contexto antes de carregar os pesos')
    code('''if not MODEL_ID or '/' not in MODEL_ID: raise ValueError('Preencha MODEL_ID com organização/checkpoint.')
import torch
from huggingface_hub import HfApi
from transformers import AutoTokenizer,AutoConfig
from importlib.metadata import version as package_version
if not torch.cuda.is_available(): raise RuntimeError('Selecione runtime Colab com GPU CUDA.')
gpu_name=torch.cuda.get_device_name(0)
capability=torch.cuda.get_device_capability(0)
free_bytes,total_bytes=torch.cuda.mem_get_info()
revision=HfApi().model_info(MODEL_ID,revision=MODEL_REVISION).sha
if not revision: raise RuntimeError('Commit não resolvido')
tokenizer=AutoTokenizer.from_pretrained(MODEL_ID,revision=revision,trust_remote_code=False)
hf_config=AutoConfig.from_pretrained(MODEL_ID,revision=revision,trust_remote_code=False)
text_config=getattr(hf_config,'text_config',hf_config)
native_context=getattr(text_config,'max_position_embeddings',None)
def encode_prompt(prompt):
    return list(tokenizer.apply_chat_template([{'role':'user','content':prompt}],tokenize=True,
                add_generation_prompt=True,return_dict=False,**CHAT_TEMPLATE_OPTIONS))
lengths={r['question ID']:len(encode_prompt(r['prompt'])) for r in rows}
engine_options=select_gpu_profile(GPU_PROFILE,gpu_name,capability,torch.version.cuda,
                                  native_context,max(lengths.values()),BUDGETS[-1],MAX_MODEL_LEN,
                                  getattr(text_config,'model_type',getattr(hf_config,'model_type','')))
if DTYPE_OVERRIDE is not None: engine_options['dtype']=DTYPE_OVERRIDE
engine_options.update(quantization=QUANTIZATION,seed=SEED)
if GPU_PROFILE=='T4' and engine_options['dtype']=='bfloat16':
    raise ValueError('T4 não suporta o dtype BF16 escolhido.')
if free_bytes < total_bytes*engine_options['gpu_memory_utilization']:
    raise RuntimeError('GPU já ocupada além da margem do perfil; reinicie o runtime.')
if GPU_PROFILE=='G4':
    probe=torch.ones((16,16),device='cuda',dtype=torch.bfloat16)
    probe_result=probe@probe
    torch.cuda.synchronize()
    del probe,probe_result
config={'version':VERSION,'model_id':MODEL_ID,'revision':revision,'gpu_profile':GPU_PROFILE,
        'gpu':gpu_name,'gpu_capability':list(capability),'gpu_memory_bytes':total_bytes,
        'cuda':torch.version.cuda,'engine':engine_options,'group_size':engine_options['max_num_seqs'],
        'batching':'input_order_windows_v2_retry_rounds_by_id','seed':SEED,'temperature':0,'budgets':BUDGETS,
        'chat_template_options':CHAT_TEMPLATE_OPTIONS,'structured_output':SCHEMA,'generation_config':'vllm',
        'prompt_lengths':lengths,'prompt_source':'literal XLSX prompt column','response_sources':response_sources,
        'implementation_sha256':IMPLEMENTATION_SHA256,
        'packages':{p:package_version(p) for p in ['vllm','torch','transformers','huggingface_hub','openpyxl']}}
print(f'GPU real: {gpu_name} | VRAM livre/total: {free_bytes/2**30:.1f}/{total_bytes/2**30:.1f} GiB')
print('Perfil efetivo:',json.dumps(engine_options))
print('Tamanho do lote:',config['group_size'],'| maior prompt:',max(lengths.values()))
''')
    md('## Preparar ou retomar a campanha')
    code('''run_dir,destination=prepare(PROJECT_ROOT,TEACHER_ROOT,GENERATION_ROOT,rows,INPUT_PATH,config,RESUME_RUN_DIR)
print('Campanha (guarde para retomada):',run_dir)
print('Destino:',destination)
from collections import Counter
_,states=reconcile(run_dir,rows,config)
print(Counter(s['state'] for s in states.values()))
''')
    md('## Carregar o modelo uma vez e preparar a inferência em lote')
    code('''from vllm import LLM,SamplingParams
from vllm.sampling_params import StructuredOutputsParams
SamplingParams(temperature=0,max_tokens=BUDGETS[0],structured_outputs=StructuredOutputsParams(json=SCHEMA))
try:
    engine=LLM(model=config['model_id'],revision=config['revision'],tokenizer_revision=config['revision'],
               generation_config='vllm',trust_remote_code=False,**config['engine'])
except Exception as exc:
    raise RuntimeError('Falha ao carregar checkpoint no perfil '+config['gpu_profile']+': '+str(exc)) from exc
infer_batch=make_infer_batch(engine,engine.get_tokenizer(),config,SamplingParams,StructuredOutputsParams,SCHEMA)
''')
    md('## Gerar — execute explicitamente\nOs lotes usam os prompts literais do XLSX. Somente truncamentos permitem até cinco retentativas com mais tokens; a temperatura permanece zero.')
    code('states=run_generation(run_dir,rows,config,infer_batch)\n')
    md('## Resumo e publicação da prova completa')
    code('''work,states=reconcile(run_dir,rows,config)
print(Counter(s['state'] for s in states.values()))
print({qid:s for qid,s in states.items() if s['state']!='accepted'})
print('Trabalho:',run_dir/'working.xlsx','| revisão clínica: pendente')
''')
    code('''published=publish(run_dir,destination,rows,config)
for version,entry in published.items(): print(version,entry)
''')
    for i,c in enumerate(cells):
        c['id']=f'{version}-local-{i:02d}'
        if c['cell_type']=='code':ast.parse(''.join(c['source']))
    nb={'nbformat':4,'nbformat_minor':5,'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'},
        'language_info':{'name':'python'},'colab':{'name':title+'.ipynb'}},'cells':cells}
    (ROOT/(title+'.ipynb')).write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
    print(title,':',len(cells),'células')
