"""Portable implementation embedded verbatim in Build New Question Local.ipynb."""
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
TARGET = dict(zip('ABCD', 'BCDA'))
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

def validate_input(path, sheet, template, expected_hash):
    raw = Path(path).read_bytes()
    if digest(raw) != expected_hash:
        raise ValueError('Hash diferente do insumo aprovado de 432 itens')
    rows = read_table(path, sheet)
    if len(rows) != 432:
        raise ValueError('Esta campanha exige 432 itens')
    seen = set()
    for r in rows:
        if any(not isinstance(r.get(k), str) or not r[k].strip() for k in FIELDS):
            raise ValueError('Campos de entrada vazios')
        if r['question ID'] in seen:
            raise ValueError('ID duplicado')
        seen.add(r['question ID'])
        split_question(r['original question'])
        if r['Original Answer'] not in TARGET:
            raise ValueError('Gabarito original inválido')
        expected = template.replace('{QUESTAO_ORIGINAL}', r['original question']).replace('{LETRA_ALVO}', TARGET[r['Original Answer']])
        if r['prompt'] != expected:
            raise ValueError('Template incompatível: ' + r['question ID'])
    return [{k:r[k] for k in FIELDS} for r in rows]

def prepare(root, teacher, generation, rows, path, config, resume=None):
    name = config['model_id'].rsplit('/', 1)[-1].lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]*', name) or '/' not in config['model_id']:
        raise ValueError('Informe organização/checkpoint válido')
    dest = Path(teacher) / name
    dest.mkdir(parents=True, exist_ok=True)
    with exclusive(dest):
        identity = dest / 'model_identity.json'
        if identity.exists() and read_json(identity)['model_id'] != config['model_id']:
            raise ValueError('Colisão entre IDs completos')
        write_json(identity, {'model_id':config['model_id']})
        signature = dict(config=config, input_sha256=digest(Path(path).read_bytes()), rows=rows)
        if resume:
            run = Path(resume).resolve()
            if run.parent != (Path(generation) / name).resolve():
                raise ValueError('Pasta de retomada incompatível')
            manifest = read_json(run / 'manifest.json')
            if manifest['signature'] != signature:
                raise ValueError('Entrada/configuração mudou; retomada recusada')
            if digest((run/'input_snapshot.xlsx').read_bytes()) != signature['input_sha256']:
                raise ValueError('Snapshot alterado')
        else:
            if any(dest.glob('*.xlsx')):
                raise FileExistsError('Já há provas deste gerador; campanha nova bloqueada')
            parent = Path(generation) / name
            if parent.exists() and any(parent.glob('*/manifest.json')):
                raise FileExistsError('Campanha anterior encontrada; use RESUME_RUN_DIR')
            run = parent / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid.uuid4().hex[:8])
            run.mkdir(parents=True)
            (run/'attempts').mkdir()
            atomic(run/'input_snapshot.xlsx', Path(path).read_bytes())
            write_json(run/'manifest.json', {'signature':signature, 'clinical_review':'pending', 'ignored_input_columns':['New Question','correct_answer']})
            atomic(run/'generation_prompts.jsonl', ''.join(json.dumps({'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],'prompt':r['prompt']},ensure_ascii=False)+'\n' for r in rows).encode())
        reconcile(run, rows, config)
        return run, dest

def reconcile(run, rows, config):
    expected = {r['question ID']:r for r in rows}
    histories = {qid:[] for qid in expected}
    for p in sorted((run/'attempts').glob('*.json')):
        rec = read_json(p)
        qid = rec['question ID']
        if qid not in expected or rec['Revalida ID'] != expected[qid]['Revalida ID'] or rec['prompt_sha256'] != digest(expected[qid]['prompt'].encode()) or rec['config'] != config:
            raise ValueError('Tentativa com identidade divergente')
        histories[qid].append(rec)
    result, report = [], {}
    for r in rows:
        qid = r['question ID']
        history = sorted(histories[qid], key=lambda a:a['attempt'])
        state, question, truncations = 'pending', '', 0
        for i,a in enumerate(history):
            if a['attempt'] != i+1 or truncations >= 6 or a['max_tokens'] != BUDGETS[truncations] or (i and state not in ('truncated','engine_error')):
                raise ValueError('Sequência de tentativas inválida')
            count, finish = a.get('output_tokens'), a.get('finish_reason')
            if a.get('error'):
                state = 'engine_error'
            elif not isinstance(count,int) or count < 0 or finish is None:
                state = 'instrumentation_error'
            elif finish == 'length' or count >= BUDGETS[truncations]:
                truncations += 1
                state = 'truncation_exhausted' if truncations == 6 else 'truncated'
            elif finish != 'stop':
                state = 'incomplete'
            else:
                try:
                    question = validate_output(a['text'], r['original question'])
                    state = 'accepted'
                except (ValueError,TypeError,UnicodeError) as exc:
                    state = 'invalid: ' + str(exc)
        result.append({**r, 'New Question':question if state=='accepted' else '', 'correct_answer':TARGET[r['Original Answer']] if state=='accepted' else ''})
        report[qid] = {'state':state,'attempts':len(history),'budget_index':truncations,'target':TARGET[r['Original Answer']], 'unchanged_stem':state=='accepted' and split_question(question)[0]==split_question(r['original question'])[0]}
    write_table(run/'working.xlsx', FIELDS+['New Question','correct_answer'], result)
    stream = io.StringIO(newline='')
    writer=csv.DictWriter(stream,fieldnames=FIELDS+['New Question','correct_answer']);writer.writeheader();writer.writerows(result)
    atomic(run/'working.csv',stream.getvalue().encode())
    write_json(run/'validation.json',report)
    return result, report

def run_generation(run, rows, config, infer):
    with exclusive(run):
        result, report = reconcile(run,rows,config)
        for index,r in enumerate(rows):
            qid=r['question ID']; state=report[qid]
            while state['state'] in ('pending','truncated','engine_error'):
                attempt=state['attempts']+1
                record={'question ID':qid,'Revalida ID':r['Revalida ID'],'prompt_sha256':digest(r['prompt'].encode()),'config':config,'attempt':attempt,'max_tokens':BUDGETS[state['budget_index']]}
                try:
                    record.update(infer(r['prompt'],record['max_tokens']))
                except Exception as exc:
                    record.update(error=type(exc).__name__+': '+str(exc))
                record['timestamp']=datetime.now(timezone.utc).isoformat()
                # Bruto primeiro: retomada reconcilia mesmo se working falhar depois.
                write_json(run/'attempts'/f'{index:04d}_{attempt:02d}.json',record)
                result,report=reconcile(run,rows,config);state=report[qid]
                print(qid,state,flush=True)
                if record.get('error'):
                    raise RuntimeError('Erro de infraestrutura registrado; consulte a tentativa antes de continuar')
    return report

def publish(run, dest, rows, config, ad_template, e_template):
    with exclusive(run), exclusive(dest):
        work, report = reconcile(run,rows,config)
        if any(r['state']!='accepted' for r in report.values()):
            raise ValueError('Há itens pendentes; publicação bloqueada')
        publication=run/'publication.json'
        registry=read_json(publication) if publication.exists() else {}
        for version in ('shift1','shift1_e'):
            name=dest.name; path=dest/f'{name}_{version}.xlsx'
            if version=='shift1':
                output=[{'question ID':r['question ID'],'Revalida ID':r['Revalida ID'],'question':plain(r['New Question']),'correct_answer':r['correct_answer'],'model':config['model_id']} for r in work]
                template=ad_template;placeholder='{QUESTION}'
            else:
                base=dest/f'{name}_shift1.xlsx'
                if digest(base.read_bytes())!=registry['shift1']['sha256']:
                    raise ValueError('Shift1 alterada')
                output=read_table(base)
                for r in output:
                    split_question(r['question'])
                    r['question']+='\n'+E_OPTION
                template=e_template;placeholder='{QUESTION_E}'
            for r in output:r['prompt']=template.replace(placeholder,r['question'])
            if path.exists():
                if read_table(path)!=output:
                    raise FileExistsError('Prova existente divergente; não sobrescrever')
                if version in registry and digest(path.read_bytes())!=registry[version]['sha256']:
                    raise ValueError('Hash de publicação divergente')
            else:
                write_table(path,PROOF,output)
            registry[version]={'path':str(path),'sha256':digest(path.read_bytes()),'rows':len(output),'clinical_review':'pending','input_sha256':read_json(run/'manifest.json')['signature']['input_sha256']}
            write_json(publication,registry)
        return registry
