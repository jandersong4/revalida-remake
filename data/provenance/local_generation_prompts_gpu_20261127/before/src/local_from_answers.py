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
VERSION = 'from_answers'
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

def build_prompt(original, letter, template):
    if letter not in ('A', 'B', 'C', 'D'):
        raise ValueError('Gabarito original inválido')
    split_question(original)  # validate A–D including absence of E
    text = original.replace('\r\n', '\n')
    markers = list(re.finditer(r'(?m)^([A-D])\)\s*', text))
    options = [plain(text[m.end():markers[i+1].start() if i < 3 else len(text)].strip())
               for i, m in enumerate(markers)]
    listed = '\n'.join(f'{key}) {option}' for key, option in zip('ABCD', options))
    # Single substitution pass: braces in source options are literal data.
    return re.sub(r'\{ALTERNATIVAS\}|\{LETRA\}',
                  lambda m: listed if m[0] == '{ALTERNATIVAS}' else letter, template)


def validate_input(path, sheet, template, expected_hash):
    raw = Path(path).read_bytes()
    if digest(raw) != expected_hash:
        raise ValueError('Hash diferente do insumo From Answers aprovado de 432 itens')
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
        if r['prompt'] != build_prompt(r['original question'], r['Original Answer'], template):
            raise ValueError('Template incompatível: ' + r['question ID'])
    if Path(path).read_bytes() != raw:
        raise RuntimeError('Entrada mudou durante validação')
    return [{k:r[k] for k in FIELDS} for r in rows]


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
    return manifest


def prepare(root, teacher, generation, rows, path, config, resume=None, sheet='Questions'):
    root, teacher, generation, path = [Path(p).resolve() for p in (root, teacher, generation, path)]
    if not all(p.is_relative_to(root) for p in (teacher, generation, path)):
        raise ValueError('Caminhos devem permanecer na pasta do projeto')
    if config.get('version') != VERSION:
        raise ValueError('Configuração deve identificar from_answers')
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
            if any(dest.glob(f'{name}_{VERSION}*.xlsx')):
                raise FileExistsError('Prova From Answers já existe; nova campanha bloqueada')
            if parent.exists() and any(parent.iterdir()):
                raise FileExistsError('Campanha From Answers anterior encontrada; use RESUME_RUN_DIR')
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
                'normalization':'italic markup removed only in input alternatives; generated question preserved',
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
                       'correct_answer':r['Original Answer'] if state=='accepted' else ''})
        report[qid] = {'state':state, 'attempts':len(history), 'budget_index':truncations,
                       'target':r['Original Answer'], 'clinical_review':'pending',
                       'unchanged_stem':state=='accepted' and split_question(question)[0]==split_question(r['original question'])[0]}
    write_table(run/'working.xlsx', FIELDS+['New Question','correct_answer'], result)
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=FIELDS+['New Question','correct_answer'])
    writer.writeheader(); writer.writerows(result)
    atomic(run/'working.csv', stream.getvalue().encode())
    write_json(run/'validation.json', report)
    return result, report


def run_generation(run, rows, config, infer):
    run = Path(run)
    with exclusive(run):
        _, report = reconcile(run, rows, config)
        for index, r in enumerate(rows):
            qid = r['question ID']
            state = report[qid]
            while state['state'] in ('pending', 'truncated', 'engine_error'):
                verify_campaign(run, rows, config)
                attempt = state['attempts']+1
                record = {'version':VERSION, 'question ID':qid, 'Revalida ID':r['Revalida ID'],
                          'prompt_sha256':digest(r['prompt'].encode()), 'config':config,
                          'attempt':attempt, 'max_tokens':BUDGETS[state['budget_index']]}
                try:
                    output = infer(r['prompt'], record['max_tokens'])
                    if not isinstance(output, dict):
                        raise TypeError('Motor deve retornar metadados e texto em um objeto')
                    # A inferência nunca pode substituir a identidade da solicitação.
                    record.update({k:output.get(k) for k in ('text','finish_reason','output_tokens','input_tokens')})
                except Exception as exc:
                    record['error'] = type(exc).__name__ + ': ' + str(exc)
                record['timestamp'] = datetime.now(timezone.utc).isoformat()
                write_json(run/'attempts'/f'{index:04d}_{attempt:02d}.json', record)
                _, report = reconcile(run, rows, config)
                state = report[qid]
                print(qid, state, flush=True)
                if record.get('error'):
                    raise RuntimeError('Erro de infraestrutura registrado; consulte a tentativa e retome explicitamente')
    return report


def publish(run, dest, rows, config, ad_template):
    run, dest = Path(run).resolve(), Path(dest).resolve()
    with exclusive(run), exclusive(dest):
        manifest = verify_campaign(run, rows, config)
        if str(dest) != manifest['destination'] or read_json(dest/'model_identity.json')['model_id'] != config['model_id']:
            raise ValueError('Destino ou identidade divergente')
        work, report = reconcile(run, rows, config)
        if len(work) != 432 or any(r['state']!='accepted' for r in report.values()):
            raise ValueError('Publicação exige 432 itens aceitos')
        output = []
        for r in work:
            question = r['New Question']
            output.append({'question ID':r['question ID'], 'Revalida ID':r['Revalida ID'],
                           'question':question, 'correct_answer':r['Original Answer'],
                           'prompt':ad_template.replace('{QUESTION}', question), 'model':config['model_id']})
        path = dest / f'{dest.name}_{VERSION}.xlsx'
        publication = run / 'publication.json'
        previous = read_json(publication) if publication.exists() else None
        if path.exists():
            # Se houve interrupção após gravar o XLSX, a igualdade completa comprova o conteúdo.
            if read_table(path) != output:
                raise FileExistsError('Prova existente divergente; não sobrescrever')
            if previous and digest(path.read_bytes()) != previous['sha256']:
                raise ValueError('Hash de publicação divergente')
        else:
            if previous:
                raise FileNotFoundError('Prova publicada foi removida; investigar antes de restaurar')
            write_table(path, PROOF, output)
        registry = {'version':VERSION, 'path':str(path), 'sha256':digest(path.read_bytes()),
                    'rows':len(output), 'columns':PROOF, 'clinical_review':'pending',
                    'input_sha256':manifest['signature']['input_sha256'],
                    'rule':'original answer; generated question preserved; A-D response template',
                    'model_id':config['model_id']}
        write_json(publication, registry)
        return registry
