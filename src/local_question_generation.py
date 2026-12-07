"""Standalone From Answers pipeline embedded in the Colab notebook."""
import csv
import hashlib
import io
import json
import os
import re
import uuid
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
from openpyxl import Workbook, load_workbook

FIELDS = ['question ID', 'Revalida ID', 'original question', 'Original Answer', 'prompt']
PROOF = ['question ID', 'Revalida ID', 'question', 'correct_answer', 'prompt', 'model']
VERSION = 'shift1'
E_OPTION = 'E) Nenhuma das alternativas anteriores está correta.'
SCHEMA = dict(type='object', properties={'question': {'type': 'string'}}, required=['question'], additionalProperties=False)
BUDGETS = [1200, 1600, 2000, 2400, 2800, 3200]

def digest(data):
    return hashlib.sha256(data).hexdigest()

def read_json(p):
    return json.loads(Path(p).read_text())

def atomic(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('.' + p.name + '.' + uuid.uuid4().hex)
    try:
        tmp.write_bytes(data)
        if tmp.read_bytes() != data:
            raise IOError('Falha na leitura de volta: ' + str(p))
        os.replace(tmp, p)
        if p.read_bytes() != data:
            raise IOError('Falha após publicação: ' + str(p))
    finally:
        tmp.unlink(missing_ok=True)

def write_json(p, obj):
    atomic(p, (json.dumps(obj, ensure_ascii=False, indent=2) + '\n').encode())

@contextmanager
def exclusive(folder):
    # mkdir é verificado no mount; uma interrupção pode exigir remover o lock manualmente.
    lock = Path(folder) / '.writer-lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise RuntimeError(f'Escritor ativo ou lock de runtime interrompido: {lock}. Confirme que não há outro runtime antes de remover o lock.')
    try:
        yield
    finally:
        lock.rmdir()

def read_table(path, sheet='Questions'):
    path = Path(path)
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))
    with path.open('rb') as f:
        wb = load_workbook(f, read_only=True)
        try:
            rows = list(wb[sheet].values)
            header = list(rows[0])
            if len(header) != len(set(header)):
                raise ValueError('Cabeçalhos duplicados')
            return [dict(zip(header, ['' if v is None else str(v) for v in row])) for row in rows[1:]]
        finally:
            wb.close()

def write_table(path, fields, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Questions'
    ws.append(fields)
    for row in rows:
        ws.append([row.get(k, '') for k in fields])
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                if len(cell.value) > 32767:
                    raise ValueError('Texto excede limite XLSX')
                cell.data_type = 's'
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    data = stream.getvalue()
    check = load_workbook(io.BytesIO(data), read_only=True)
    try:
        values = list(check['Questions'].values)
        expected = [tuple(fields)] + [tuple(row.get(k, '') or None for k in fields) for row in rows]
        if values != expected:
            raise IOError('XLSX não confere após reabertura')
    finally:
        check.close()
    atomic(path, data)

def plain(text):
    return re.sub(r'\*([^*\n]+)\*', r'\1', text)

def split_question(text):
    text = text.replace('\r\n', '\n')
    markers = list(re.finditer(r'(?m)^([A-E])\)\s*', text))
    if [m[1] for m in markers] != list('ABCD'):
        raise ValueError('Alternativas A–D ausentes, repetidas, fora de ordem ou E indevida')
    stem = text[:markers[0].start()].strip()
    opts = [text[m.end():markers[i+1].start() if i < 3 else len(text)].strip() for i,m in enumerate(markers)]
    if not stem or not all(opts):
        raise ValueError('Enunciado/alternativa vazios')
    return stem, [plain(re.sub(r'[ \t]*(?:\n[ \t]*)+', ' ', x)) for x in opts]

def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Chave duplicada')
    return obj

def validate_output(text, original):
    obj = json.loads(text, object_pairs_hook=unique_keys)
    if not isinstance(obj, dict) or set(obj) != {'question'} or not isinstance(obj['question'], str):
        raise ValueError('Esquema JSON inválido')
    question = obj['question']
    if split_question(question)[1] != split_question(original)[1]:
        raise ValueError('Alternativas modificadas')
    if len(question) > 32767 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', question):
        raise ValueError('Texto incompatível com XLSX')
    question.encode('utf-8')
    return question

def validate_input(path, sheet, expected_hash):
    raw = Path(path).read_bytes()
    if digest(raw) != expected_hash:
        raise ValueError('Hash diferente do XLSX de prompts aprovado de 432 itens')
    rows = read_table(path, sheet)
    if len(rows) != 432:
        raise ValueError('Esta campanha exige 432 itens')
    seen = set()
    for r in rows:
        if any(not isinstance(r.get(k), str) or not r[k].strip() for k in FIELDS):
            raise ValueError('Campos de entrada vazios')
        if r['question ID'] != r['question ID'].strip() or r['question ID'] in seen:
            raise ValueError('ID duplicado ou com espaços externos')
        seen.add(r['question ID'])
        split_question(r['original question'])
        if r['Original Answer'] not in ('A','B','C','D'):
            raise ValueError('Gabarito original inválido')
    if Path(path).read_bytes() != raw:
        raise RuntimeError('Entrada mudou durante validação')
    # No template reconstruction or rewriting of the XLSX prompt.
    return [{k:r[k] for k in FIELDS} for r in rows]


def reference_rows(path, rows, e=False):
    reference = read_table(path)
    if len(reference) != len(rows):
        raise ValueError('Prova de referência tem quantidade de itens diferente')
    for original,r in zip(reference,rows):
        if (original['question ID'], original['Revalida ID']) != (r['question ID'], r['Revalida ID']):
            raise ValueError('IDs/ordem da referência divergentes')
        if original['model'] != 'original' or original['correct_answer'] != r['Original Answer']:
            raise ValueError('Origem/gabarito da referência divergente')
        question = original['question']
        base = question[:-len('\n'+E_OPTION)] if e and question.endswith('\n'+E_OPTION) else question
        if e and base == question:
            raise ValueError('Referência E sem a linha E esperada')
        if split_question(base)[1] != split_question(r['original question'])[1]:
            raise ValueError('Alternativas da referência divergentes')
        if not isinstance(original['prompt'],str) or original['prompt'].count(question) != 1:
            raise ValueError('Prompt da referência não contém exatamente uma cópia da questão')
    return reference


def response_prompt(reference, question):
    # Reuse all instruction text from the source workbook; only the question changes.
    return reference['prompt'].replace(reference['question'],question,1)


def verify_campaign(run, rows, config):
    run = Path(run)
    manifest = read_json(run / 'manifest.json')
    signature = manifest['signature']
    if config.get('version') != VERSION or manifest['version'] != VERSION:
        raise ValueError('Versão de campanha incompatível')
    if signature['config'] != config or signature['rows'] != rows:
        raise ValueError('Configuração ou itens alterados')
    for path in (Path(manifest['input_path']), run / 'input_snapshot.xlsx'):
        if digest(path.read_bytes()) != signature['input_sha256']:
            raise ValueError('Entrada ou snapshot alterado')
    if digest((run / 'generation_prompts.jsonl').read_bytes()) != manifest['prompts_sha256']:
        raise ValueError('Registro dos prompts alterado')
    for reference in config.get('response_sources', {}).values():
        if digest(Path(reference['path']).read_bytes()) != reference['sha256']:
            raise ValueError('XLSX de referência de respostas alterado')
    return manifest


def prepare(root, teacher, generation, rows, path, config, resume=None, sheet='Questions'):
    root, teacher, generation, path = [Path(p).resolve() for p in (root, teacher, generation, path)]
    if not all(p.is_relative_to(root) for p in (teacher, generation, path)):
        raise ValueError('Caminhos devem permanecer na pasta do projeto')
    if config.get('version') != VERSION:
        raise ValueError('Configuração deve identificar shift1')
    model_id = config['model_id']
    name = model_id.rsplit('/', 1)[-1].lower()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*', model_id):
        raise ValueError('Informe organização/checkpoint válido')
    dest = teacher / name
    dest.mkdir(parents=True, exist_ok=True)
    signature = dict(config=config, input_sha256=digest(path.read_bytes()), rows=rows)
    source = read_table(path, sheet)
    if [{k:r[k] for k in FIELDS} for r in source] != rows:
        raise ValueError('Itens divergem da entrada')
    with exclusive(dest):
        identity = dest / 'model_identity.json'
        if identity.exists() and read_json(identity)['model_id'] != model_id:
            raise ValueError('Colisão entre IDs completos')
        if not identity.exists() and (any(dest.glob('*.xlsx')) or (generation / name).exists()):
            raise ValueError('Pasta ocupada sem identidade verificável; não assumir o gerador')
        write_json(identity, {'model_id':model_id})
        parent = generation / name / VERSION
        if resume:
            run = Path(resume).resolve()
            if run.parent != parent:
                raise ValueError('Pasta de retomada incompatível com a versão')
            manifest = verify_campaign(run, rows, config)
            if manifest['signature'] != signature or manifest['input_sheet'] != sheet or Path(manifest['destination']) != dest:
                raise ValueError('Entrada, aba ou destino mudou')
        else:
            if any(dest.glob(f'{name}_shift1*.xlsx')):
                raise FileExistsError('Prova Shift 1 já existe; nova campanha bloqueada')
            if parent.exists() and any(parent.iterdir()):
                raise FileExistsError('Campanha Shift 1 anterior encontrada; use RESUME_RUN_DIR')
            run = parent / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid.uuid4().hex[:8])
            run.mkdir(parents=True)
            (run / 'attempts').mkdir()
            atomic(run / 'input_snapshot.xlsx', path.read_bytes())
            prompts = ''.join(json.dumps({'question ID':r['question ID'], 'Revalida ID':r['Revalida ID'],
                                        'prompt':r['prompt']}, ensure_ascii=False)+'\n' for r in rows).encode()
            atomic(run / 'generation_prompts.jsonl', prompts)
            write_json(run / 'manifest.json', {
                'version':VERSION, 'signature':signature, 'input_path':str(path), 'input_sheet':sheet,
                'destination':str(dest), 'prompts_sha256':digest(prompts),
                'clinical_review':'pending', 'ignored_input_columns':['New Question', 'correct_answer'],
                'prompt_source':'literal XLSX prompt column; no reconstruction',
                'normalization':'italic delimiters removed in published questions; raw preserved',
            })
        reconcile(run, rows, config)
    return run, dest


def reconcile(run, rows, config):
    run = Path(run)
    verify_campaign(run, rows, config)
    expected = {r['question ID']:r for r in rows}
    if len(expected) != len(rows):
        raise ValueError('IDs duplicados')
    histories = {qid:[] for qid in expected}
    for p in sorted((run/'attempts').glob('*.json')):
        rec = read_json(p)
        qid = rec['question ID']
        if (qid not in expected or rec.get('version') != VERSION or
                rec['Revalida ID'] != expected[qid]['Revalida ID'] or
                rec['prompt_sha256'] != digest(expected[qid]['prompt'].encode()) or rec['config'] != config):
            raise ValueError('Tentativa com identidade divergente')
        histories[qid].append(rec)
    result, report = [], {}
    for r in rows:
        qid = r['question ID']
        history = sorted(histories[qid], key=lambda a:a['attempt'])
        state, question, truncations = 'pending', '', 0
        for i, a in enumerate(history):
            if (a['attempt'] != i+1 or truncations >= len(BUDGETS) or
                    a['max_tokens'] != BUDGETS[truncations] or
                    (i and state not in ('truncated', 'engine_error'))):
                raise ValueError('Sequência de tentativas inválida')
            count, finish, input_count = a.get('output_tokens'), a.get('finish_reason'), a.get('input_tokens')
            if a.get('error'):
                state = 'engine_error'
            elif type(count) is not int or count < 0 or type(input_count) is not int or input_count < 1 or not finish:
                state = 'instrumentation_error'
            elif finish == 'length' or count >= BUDGETS[truncations]:
                truncations += 1
                state = 'truncation_exhausted' if truncations == len(BUDGETS) else 'truncated'
            elif finish != 'stop':
                state = 'incomplete'
            else:
                try:
                    question = validate_output(a.get('text'), r['original question'])
                    state = 'accepted'
                except (ValueError, TypeError, UnicodeError) as exc:
                    state = 'invalid: ' + str(exc)
        result.append({**r, 'New Question':question if state=='accepted' else '',
                       'correct_answer':dict(zip('ABCD','BCDA'))[r['Original Answer']] if state=='accepted' else ''})
        report[qid] = {'state':state, 'attempts':len(history), 'budget_index':truncations,
                       'target':dict(zip('ABCD','BCDA'))[r['Original Answer']], 'clinical_review':'pending',
                       'unchanged_stem':state=='accepted' and split_question(question)[0]==split_question(r['original question'])[0]}
    write_table(run/'working.xlsx', FIELDS+['New Question','correct_answer'], result)
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=FIELDS+['New Question','correct_answer'])
    writer.writeheader(); writer.writerows(result)
    atomic(run/'working.csv', stream.getvalue().encode())
    write_json(run/'validation.json', report)
    return result, report


def run_generation(run, rows, config, infer_batch):
    run = Path(run)
    size = config['group_size']
    if type(size) is not int or size < 1:
        raise ValueError('Tamanho de lote inválido')
    with exclusive(run):
        _, report = reconcile(run,rows,config)
        # Fixed input-order windows; retry rounds contain only truncated items in that window.
        for start in range(0,len(rows),size):
            window = list(enumerate(rows))[start:start+size]
            while True:
                jobs = []
                for index,r in window:
                    state = report[r['question ID']]
                    if state['state'] in ('pending','truncated','engine_error'):
                        jobs.append({'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],
                                     'prompt':r['prompt'],'max_tokens':BUDGETS[state['budget_index']],
                                     'attempt':state['attempts']+1,'index':index})
                if not jobs:
                    break
                verify_campaign(run,rows,config)
                try:
                    outputs = infer_batch(jobs)
                    expected = {(j['question ID'],j['Revalida ID']) for j in jobs}
                    keys = [(o['question ID'],o['Revalida ID']) for o in outputs]
                    if len(keys)!=len(set(keys)) or set(keys)!=expected:
                        raise ValueError('IDs de saídas desconhecidos, duplicados ou ausentes')
                    indexed = {key:out for key,out in zip(keys,outputs)}
                except Exception as exc:
                    indexed = {(j['question ID'],j['Revalida ID']):{'error':type(exc).__name__+': '+str(exc)} for j in jobs}
                for job in jobs:
                    output = indexed[(job['question ID'],job['Revalida ID'])]
                    record = {'version':VERSION,'question ID':job['question ID'],'Revalida ID':job['Revalida ID'],
                              'prompt_sha256':digest(job['prompt'].encode()),'config':config,
                              'attempt':job['attempt'],'max_tokens':job['max_tokens'],
                              'timestamp':datetime.now(timezone.utc).isoformat()}
                    record.update({k:output.get(k) for k in ('text','finish_reason','output_tokens','input_tokens','error')})
                    write_json(run/'attempts'/f"{job['index']:04d}_{job['attempt']:02d}.json",record)
                _, report = reconcile(run,rows,config)
                print({j['question ID']:report[j['question ID']] for j in jobs},flush=True)
                if any(output.get('error') for output in indexed.values()):
                    raise RuntimeError('Erro de infraestrutura registrado; retome explicitamente após diagnóstico')
    return report


def publish(run, dest, rows, config):
    run,dest=Path(run).resolve(),Path(dest).resolve()
    with exclusive(run),exclusive(dest):
        manifest=verify_campaign(run,rows,config)
        if str(dest)!=manifest['destination'] or read_json(dest/'model_identity.json')['model_id']!=config['model_id']:
            raise ValueError('Destino ou identidade divergente')
        work,report=reconcile(run,rows,config)
        if len(work)!=432 or any(r['state']!='accepted' for r in report.values()):
            raise ValueError('Publicação exige 432 itens aceitos')
        refs={key:reference_rows(value['path'],rows,e=key=='original_e') for key,value in config['response_sources'].items()}
        publication=run/'publication.json'
        registry=read_json(publication) if publication.exists() else {}
        versions=('shift1','shift1_e') if VERSION=='shift1' else ('from_answers',)
        for version in versions:
            path=dest/f'{dest.name}_{version}.xlsx'
            output=[]
            if version=='shift1_e':
                base_path=dest/f'{dest.name}_shift1.xlsx'
                if digest(base_path.read_bytes())!=registry['shift1']['sha256']:
                    raise ValueError('Shift 1 publicada foi alterada')
                base=read_table(base_path)
            for i,r in enumerate(work):
                question=plain(r['New Question']) if VERSION=='shift1' else r['New Question']
                if version=='shift1_e':
                    question=base[i]['question']+'\n'+E_OPTION
                ref=refs['original_e' if version=='shift1_e' else 'original'][i]
                output.append({'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],
                               'question':question,'correct_answer':r['correct_answer'],
                               'prompt':response_prompt(ref,question),'model':config['model_id']})
            previous=registry.get(version)
            if path.exists():
                if read_table(path)!=output:
                    raise FileExistsError('Prova existente divergente; não sobrescrever')
                if previous and digest(path.read_bytes())!=previous['sha256']:
                    raise ValueError('Hash de publicação divergente')
            else:
                if previous:
                    raise FileNotFoundError('Prova publicada removida; investigar antes de restaurar')
                write_table(path,PROOF,output)
            registry[version]={'version':version,'path':str(path),'sha256':digest(path.read_bytes()),
                               'rows':len(output),'columns':PROOF,'clinical_review':'pending',
                               'input_sha256':manifest['signature']['input_sha256'],
                               'response_sources':config['response_sources'],'model_id':config['model_id']}
            write_json(publication,registry)
        return registry
