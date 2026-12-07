"""Sequential hosted NVIDIA NIM Shift 1 generation; imports never call a model."""
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone

from src import local_question_generation as storage
from src.model_paths import model_name

BOLT = 'nvidia/nemotron-3.5-bolt-e4b'
INPUT_SHA256 = '7d9d55b61ac55edcb9e364cb785ad38bc7e5ffaabb3bcdd3f55239d63fd204a4'
INPUTS = {'shift1':('New Revalida Prompts.xlsx', INPUT_SHA256), 'from_answers':('From Answers Prompts.xlsx', 'fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856')}
BASE_URL = 'https://integrate.api.nvidia.com/v1'
RESPONSE_FORMAT = {'type':'json_schema','json_schema':{'name':'new_question','strict':True,'schema':storage.SCHEMA}}


def paths(root, model=BOLT, version='shift1'):
    root=Path(root).resolve(); name=model_name(model)
    if version not in INPUTS: raise ValueError('Versão de geração não suportada')
    folder=root/'data/batches/questions-nim/sample_questions'/name/version
    dest=root/'data/Teacher Questions'/name/f'{name}_{version}.xlsx'
    return folder,dest


def _check(folder):
    folder=Path(folder); state=storage.read_json(folder/'campaign.json')
    for entry in state['sources'].values():
        for name in ('path','snapshot'):
            if storage.digest(Path(entry[name]).read_bytes())!=entry['sha256']:
                raise ValueError('Entrada/referência ou snapshot mudou: '+entry[name])
    if storage.digest((folder/'prompts.jsonl').read_bytes())!=state['prompts_sha256']:
        raise ValueError('Registro dos prompts mudou')
    return state


def prepare(root, *, model=BOLT, max_retries=10, base_url=BASE_URL, enable_thinking=False, version='shift1'):
    root=Path(root).resolve()
    if model!=BOLT: raise ValueError('Este fluxo NIM habilita somente o ID completo do Nemotron Bolt')
    if type(max_retries) is not int or not 0<=max_retries<=10:raise ValueError('max_retries deve estar entre 0 e 10')
    if enable_thinking is not False:raise ValueError('Perfil aprovado exige raciocínio desligado')
    if base_url!=BASE_URL:raise ValueError('Endpoint diferente do NIM hospedado aprovado')
    folder,destination=paths(root,model,version)
    filename,input_hash=INPUTS[version]
    source=root/'data/prontos/sample_questions'/filename
    original=root/'data/Teacher Questions/original question.xlsx'
    rows=storage.validate_input(source,'Questions',input_hash)
    storage.reference_rows(original,rows)
    config={'model':model,'provider':'nvidia_nim','version':version,'base_url':base_url,
            'temperature':0,'seed':None,'enable_thinking':enable_thinking,'max_workers':1,
            'initial_max_tokens':1200,'token_increment':400,'max_tokens_ceiling':3200,
            'max_retries_per_pass':max_retries,'total_attempts_per_pass':max_retries+1,
            'response_format':RESPONSE_FORMAT,'prompt_source':'literal XLSX prompt column'}
    folder.mkdir(parents=True,exist_ok=True);destination.parent.mkdir(parents=True,exist_ok=True)
    with storage.exclusive(folder),storage.exclusive(destination.parent):
        identity=destination.parent/'model_identity.json'
        if identity.exists() and storage.read_json(identity)['model_id']!=model:raise ValueError('Colisão de IDs completos')
        registry=folder/'campaign.json'
        if registry.exists():
            state=_check(folder)
            if state['config']!=config or state['destination']!=str(destination):raise ValueError('Configuração difere da campanha existente')
            for key,path in [('input',source),('reference',original)]:
                if state['sources'][key]['path']!=str(path):raise ValueError('Caminho da fonte mudou')
            _reconcile(folder,state)
            return folder
        if any(p.name == f'{destination.parent.name}_{version}.xlsx' or p.name.startswith(f'{destination.parent.name}_{version}__') for p in destination.parent.glob('*.xlsx')):
            raise FileExistsError(f'Já existe prova {version} desse gerador; não sobrescrever')
        if not identity.exists() and any(destination.parent.glob('*.xlsx')):raise ValueError('Pasta ocupada sem identidade verificável')
        storage.write_json(identity,{'model_id':model})
        sources={}
        for key,path in [('input',source),('reference',original)]:
            snapshot=folder/f'{key}_snapshot.xlsx';storage.atomic(snapshot,path.read_bytes())
            sources[key]={'path':str(path),'snapshot':str(snapshot),'sha256':storage.digest(path.read_bytes())}
        prompts=''.join(json.dumps({'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],
                    'prompt':r['prompt']},ensure_ascii=False)+'\n' for r in rows).encode()
        storage.atomic(folder/'prompts.jsonl',prompts)
        state={'config':config,'sources':sources,'prompts_sha256':storage.digest(prompts),'destination':str(destination),
               'created_at':datetime.now(timezone.utc).isoformat(),'clinical_review':'pending',
               'question_ids':[r['question ID'] for r in rows],'rows':len(rows),'passes':[]}
        storage.write_json(registry,state);(folder/'attempts').mkdir(exist_ok=True)
        _reconcile(folder,state)
    return folder


def _rows(state):
    return [{k:r[k] for k in storage.FIELDS} for r in storage.read_table(state['sources']['input']['path'])]


def _reconcile(folder,state):
    rows=_rows(state);expected={r['question ID']:r for r in rows}
    histories={qid:[] for qid in expected}
    for path in sorted((folder/'attempts').glob('*.json')):
        a=storage.read_json(path);qid=a['question ID']
        if (qid not in expected or a['Revalida ID']!=expected[qid]['Revalida ID'] or
                a['config']!=state['config'] or a['prompt_sha256']!=storage.digest(expected[qid]['prompt'].encode())):
            raise ValueError('Identidade de tentativa divergente')
        histories[qid].append(a)
    work=[];report={}
    for r in rows:
        qid=r['question ID'];accepted=None;last=None
        for i,a in enumerate(sorted(histories[qid],key=lambda a:a['attempt'])):
            if a['attempt']!=i+1 or accepted is not None:raise ValueError('Sequência de tentativas inválida')
            last=a;status='pending'
            usage=a.get('usage') or {}; count=usage.get('completion_tokens')
            if a.get('error'):status='api_error'
            elif a.get('refusal'):status='refusal'
            elif type(count) is not int or not a.get('finish_reason'):status='instrumentation_error'
            elif a['finish_reason']=='length' or count>=a['max_tokens']:status='truncated'
            elif a['finish_reason']!='stop':status='incomplete'
            else:
                try:accepted=storage.validate_output(a.get('text'),r['original question']);status='accepted'
                except (ValueError,TypeError,UnicodeError) as exc:status='invalid: '+str(exc)
        if last is None:status='pending'
        report[qid]={'state':status,'attempts':len(histories[qid]),'last_budget':last['max_tokens'] if last else 1200,
                     'target':(dict(zip('ABCD','BCDA'))[r['Original Answer']] if state['config']['version']=='shift1' else r['Original Answer'])}
        work.append({**r,'New Question':accepted or '', 'correct_answer':report[qid]['target'] if accepted else ''})
    storage.write_table(folder/'working.xlsx',storage.FIELDS+['New Question','correct_answer'],work)
    import csv,io
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=storage.FIELDS+['New Question','correct_answer'])
    writer.writeheader();writer.writerows(work);storage.atomic(folder/'working.csv',stream.getvalue().encode())
    storage.write_json(folder/'validation.json',report)
    return rows,work,report


def report(folder):
    folder=Path(folder);state=_check(folder)
    with storage.exclusive(folder):
        _,_,items=_reconcile(folder,state)
    return {'total':state['rows'],'accepted':sum(v['state']=='accepted' for v in items.values()),
            'pending':[qid for qid,s in items.items() if s['state']!='accepted'],
            'destination':state['destination'],'items':items}


def _response_dump(response):
    if hasattr(response,'model_dump'):return response.model_dump(mode='json')
    return None


def run_pass(folder, *, client=None, max_items=None, on_progress=None):
    folder=Path(folder)
    with storage.exclusive(folder):
        state=_check(folder);rows,_,items=_reconcile(folder,state);config=state['config']
        pending=[r for r in rows if items[r['question ID']]['state']!='accepted']
        if max_items is not None:
            if type(max_items) is not int or max_items<1:raise ValueError('max_items inválido')
            pending=pending[:max_items]
        if not pending:return {'accepted':len(rows),'pending':[]}
        if client is None:
            from dotenv import load_dotenv
            from src.llm_calls import NvidiaNIMLLM
            root=folder.parents[5]
            load_dotenv(root/'.env',override=False)
            client=NvidiaNIMLLM(base_url=config['base_url'])
            if not client.api_key:raise ValueError('NVIDIA_NIM_KEY ausente no ambiente/.env')
        pass_id=len(state['passes'])+1
        state['passes'].append({'id':pass_id,'started_at':datetime.now(timezone.utc).isoformat(),
                                'ids':[r['question ID'] for r in pending]})
        storage.write_json(folder/'campaign.json',state)
        for r in pending:
            qid=r['question ID'];budget=items[qid]['last_budget']
            if items[qid]['state']=='truncated':budget=min(3200,budget+400)
            for local_attempt in range(config['total_attempts_per_pass']):
                _check(folder)
                attempt=items[qid]['attempts']+1
                a={'question ID':qid,'Revalida ID':r['Revalida ID'],'config':config,'pass_id':pass_id,
                   'attempt':attempt,'attempt_in_pass':local_attempt+1,'max_tokens':budget,
                   'prompt_sha256':storage.digest(r['prompt'].encode()),'timestamp':datetime.now(timezone.utc).isoformat()}
                try:
                    response=client.create_chat_completion(model=config['model'],prompt=r['prompt'],
                       response_format=config['response_format'],temperature=0,max_tokens=budget,
                       seed=config['seed'],enable_thinking=False)
                    a['raw_response']=_response_dump(response)
                    a['response_id']=getattr(response,'id',None);a['response_model']=getattr(response,'model',None)
                    choice=response.choices[0];usage=getattr(response,'usage',None)
                    a.update(text=choice.message.content,finish_reason=choice.finish_reason,
                             refusal=getattr(choice.message,'refusal',None),
                             usage=usage.model_dump() if hasattr(usage,'model_dump') else vars(usage) if usage is not None else None)
                except Exception as exc:
                    secret=getattr(client,'api_key',None)
                    message=str(exc).replace(secret,'<redacted>') if secret else str(exc)
                    a['error']={'type':type(exc).__name__,'message':message,'status_code':getattr(exc,'status_code',None)}
                filename=hashlib.sha256(qid.encode()).hexdigest()[:24]+f'_{attempt:05d}.json'
                storage.write_json(folder/'attempts'/filename,a)
                _,_,items=_reconcile(folder,state)
                if on_progress:on_progress(qid,items[qid])
                if items[qid]['state']=='accepted':break
                # Auth/model/contract failures are systemic: preserve and stop instead of 432*11 failing calls.
                if a.get('error',{}).get('status_code') in (400,401,403,404,422):
                    raise RuntimeError('Erro sistêmico NIM registrado; corrija o acesso/configuração antes de retomar')
                if items[qid]['state']=='truncated':budget=min(3200,budget+400)
                status_code=a.get('error',{}).get('status_code')
                if local_attempt+1<config['total_attempts_per_pass'] and (status_code==429 or (isinstance(status_code,int) and status_code>=500)):
                    from time import sleep
                    sleep(min(30,2**min(local_attempt,5)))
        state['passes'][-1]['finished_at']=datetime.now(timezone.utc).isoformat()
        storage.write_json(folder/'campaign.json',state)
        return {'accepted':sum(s['state']=='accepted' for s in items.values()),
                'pending':[qid for qid,s in items.items() if s['state']!='accepted']}


def publish(folder):
    folder=Path(folder)
    with storage.exclusive(folder):
        state=_check(folder);rows,work,items=_reconcile(folder,state)
        if len(work)!=432 or any(s['state']!='accepted' for s in items.values()):raise ValueError('Há questões pendentes; prova completa ainda não pode ser publicada')
        dest=Path(state['destination']);refs=storage.reference_rows(state['sources']['reference']['path'],rows)
        output=[]
        for r,ref in zip(work,refs):
            question=storage.plain(r['New Question']) if state['config']['version']=='shift1' else r['New Question']
            output.append({'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],'question':question,
               'correct_answer':r['correct_answer'],'prompt':storage.response_prompt(ref,question),'model':state['config']['model']})
        with storage.exclusive(dest.parent):
            if storage.read_json(dest.parent/'model_identity.json')['model_id']!=state['config']['model']:raise ValueError('Identidade de modelo divergente')
            previous=storage.read_json(folder/'publication.json') if (folder/'publication.json').exists() else None
            if dest.exists():
                if storage.read_table(dest)!=output:raise FileExistsError('Prova existente divergente; não sobrescrever')
                if previous and storage.digest(dest.read_bytes())!=previous['sha256']:raise ValueError('Hash de publicação mudou')
            else:storage.write_table(dest,storage.PROOF,output)
            provenance={'path':str(dest),'sha256':storage.digest(dest.read_bytes()),'sources':state['sources'],
                        'config':state['config'],'rows':432,'clinical_review':'pending','campaign':str(folder/'campaign.json')}
            storage.write_json(folder/'publication.json',provenance)
            storage.write_json(dest.with_suffix('.provenance.json'),provenance)
        return dest
