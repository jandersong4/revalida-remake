"""Spec 11: classificação textual e rastreável por dataset."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openpyxl import load_workbook
from src.datasets import HISTORICAL, PILOT, current_dataset, source_path
from src.llm_calls import OpenAILLM

MODEL = 'gpt-5.6-sol'
EFFORT = 'high'
TERMINAL = {'completed', 'failed', 'expired', 'cancelled'}
CATEGORIES = ('Clínica Médica', 'Cirurgia Geral', 'Ginecologia e Obstetrícia',
              'Pediatria', 'Medicina da Família e Comunidade', 'Saúde Mental', 'Saúde Coletiva')
BASE_COLUMNS = ('question_number', 'enunciado', 'A', 'B', 'C', 'D', 'image_count',
                'table', 'images', 'correct_option', 'question_id', 'revalida_id',
                'enunciado__sentences', 'enunciado__sentences_count')
SCHEMA = {'type': 'json_schema', 'json_schema': {'name': 'revalida_category',
    'strict': True, 'schema': {'type': 'object',
    'properties': {'categoria': {'type': 'string', 'enum': list(CATEGORIES)}},
    'required': ['categoria'], 'additionalProperties': False}}}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _save(path: Path, obj: Any) -> None:
    temp = path.with_name(path.name + '.writing')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temp, path)


def _manifest(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))


def template(root: Path) -> str:
    spec = (root / 'Specs' / 'Spec 11.md').read_text(encoding='utf-8')
    prompt = spec.split('````text\n', 1)[1].split('\n````', 1)[0]
    if prompt.count('[QUESTÃO]') != 1 or not prompt.endswith('[QUESTÃO] '):
        raise ValueError('Template da Spec 11 alterado ou malformado.')
    return prompt


def _read_csv(path: Path, base_columns=BASE_COLUMNS) -> tuple[list[str], list[dict[str, str]]]:
    csv.field_size_limit(sys.maxsize)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        rows = list(reader)
    if headers not in (list(base_columns), [*base_columns, 'categoria']):
        raise ValueError('Cabeçalhos CSV inesperados.')
    return headers, rows


def _read_xlsx(path: Path, base_columns=BASE_COLUMNS) -> tuple[list[str], list[dict[str, Any]]]:
    wb = load_workbook(path, read_only=True, data_only=False)
    try:
        ws = wb['Sheet1']
        values = ws.iter_rows(values_only=True)
        headers = list(next(values))
        if headers not in (list(base_columns), [*base_columns, 'categoria']):
            raise ValueError('Cabeçalhos XLSX inesperados.')
        rows = [dict(zip(headers, row)) for row in values]
    finally:
        wb.close()
    return headers, rows


def read_sources(root: str | Path, dataset: str | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    dataset = current_dataset(root, dataset)
    csv_path, xlsx_path = source_path(root, dataset), source_path(root, dataset, 'xlsx')
    base_columns = BASE_COLUMNS if dataset == HISTORICAL else (*BASE_COLUMNS, 'categoria', 'question ID', 'Revalida ID')
    ch, cr = _read_csv(csv_path, base_columns)
    xh, xr = _read_xlsx(xlsx_path, base_columns)
    if not cr or len(cr) != len(xr) or ch != xh or (dataset == HISTORICAL and len(cr) != 100):
        raise ValueError('CSV e XLSX devem ter os mesmos registros e cabeçalhos.')
    ids = []
    images_without_content = []
    for i, (c, x) in enumerate(zip(cr, xr), 2):
        cid, rid = c['question_id'], c['revalida_id']
        if not cid or not rid or cid in ids or cid != str(x['question_id']) or rid != str(x['revalida_id']):
            raise ValueError(f'IDs inválidos ou divergentes na linha {i}.')
        if dataset == PILOT and any((c[k] != value or str(x[k]) != value)
                                    for k, value in [('question ID', cid), ('Revalida ID', rid)]):
            raise ValueError(f'Identificadores do piloto divergentes: {cid}')
        for field in ('enunciado', 'A', 'B', 'C', 'D', 'correct_option'):
            if not c[field] or c[field] != x[field]:
                raise ValueError(f'{field} vazio ou divergente: {cid}')
        if not c['enunciado'].strip() or any(not c[k].strip() for k in 'ABCD'):
            raise ValueError(f'Questão incompleta: {cid}')
        cc, xc = c.get('categoria') or '', x.get('categoria') or ''
        if cc != xc or (cc and cc not in CATEGORIES):
            raise ValueError(f'Categorias divergentes ou inválidas: {cid}')
        if '[image_box]' in c['enunciado']:
            images_without_content.append(cid)
        ids.append(cid)
    if len(images_without_content) != (2 if dataset == HISTORICAL else 0):
        raise ValueError('Contagem inesperada de questões com imagem.')
    return {'root': root, 'csv_path': csv_path, 'xlsx_path': xlsx_path,
            'csv_headers': ch, 'csv_rows': cr, 'xlsx_headers': xh, 'xlsx_rows': xr,
            'ids': ids, 'image_ids': images_without_content, 'dataset': dataset}


def question(row: dict[str, str]) -> str:
    return row['enunciado'] + '\n' + '\n'.join(f'{k}) {row[k]}' for k in 'ABCD')


def _prompts(data: dict[str, Any], selected: list[str]) -> list[str]:
    t = template(data['root'])
    by_id = {r['question_id']: r for r in data['csv_rows']}
    return [t.replace('[QUESTÃO]', question(by_id[cid])) for cid in selected]


def _validate_jsonl(path: Path, ids: list[str], prompts: list[str]) -> None:
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(lines) != len(ids) or path.stat().st_size > 200_000_000:
        raise ValueError('Contagem ou tamanho do JSONL inválido.')
    for i, line in enumerate(lines):
        obj = json.loads(line)
        body = obj.get('body') or {}
        if (obj.get('custom_id') != ids[i] or obj.get('method') != 'POST'
            or obj.get('url') != OpenAILLM.BATCH_ENDPOINT
            or set(body) != {'model', 'messages', 'reasoning_effort', 'response_format'}
            or body['model'] != MODEL or body['reasoning_effort'] != EFFORT
            or body['response_format'] != SCHEMA
            or body['messages'] != [{'role': 'user', 'content': prompts[i]}]):
            raise ValueError(f'JSONL divergente na linha {i+1}.')


def prepare_run(root: str | Path, *, selected_ids: list[str] | None = None,
                retry_of: str | Path | None = None, dataset: str | None = None) -> Path:
    data = read_sources(root, dataset)
    dataset = data['dataset']
    batches = data['root'] / 'data/batches' / f'categories_{dataset}'
    pending = [r['question_id'] for r in data['csv_rows'] if not r.get('categoria')]
    if selected_ids is None:
        selected = pending
    else:
        if not selected_ids or len(set(selected_ids)) != len(selected_ids) or not set(selected_ids) <= set(pending):
            raise ValueError('Seleção deve conter somente IDs pendentes e únicos.')
        selected = [cid for cid in pending if cid in set(selected_ids)]
    if not selected:
        raise ValueError('Todas as questões já têm categoria.')
    if retry_of is not None:
        prior = Path(retry_of).resolve()
        if not prior.is_relative_to(batches) or not (prior / 'review.json').exists():
            raise ValueError('Tentativa anterior inválida.')
    for old_manifest in batches.glob('*/manifest.json'):
        old = json.loads(old_manifest.read_text(encoding='utf-8'))
        if not old.get('merged_at') and not old.get('superseded_at') and set(selected) & set(old.get('selected_ids', [])):
            raise RuntimeError(f'IDs já presentes em tentativa não reconciliada: {old_manifest.parent}')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    run_dir = batches / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    prompts = _prompts(data, selected)
    api = OpenAILLM()
    jsonl = api.create_jsonl_batch_file(MODEL, 0, prompts, file_path=run_dir / 'requests.jsonl',
                                        custom_ids=selected, response_format=SCHEMA, reasoning_effort=EFFORT)
    _validate_jsonl(jsonl, selected, prompts)
    manifest = {'run_id': run_id, 'created_at': _now(), 'retry_of': str(retry_of) if retry_of else None,
        'root': str(data['root']), 'dataset': dataset, 'csv_sha256': _hash(data['csv_path']),
        'xlsx_sha256': _hash(data['xlsx_path']), 'template_sha256': hashlib.sha256(template(data['root']).encode()).hexdigest(),
        'request_sha256': _hash(jsonl), 'all_ids': data['ids'], 'selected_ids': selected,
        'image_ids_without_content': data['image_ids'], 'model': MODEL, 'reasoning_effort': EFFORT,
        'response_format': SCHEMA, 'endpoint': OpenAILLM.BATCH_ENDPOINT,
        'openai_sdk_version': version('openai'), 'status': 'prepared',
        'input_file_id': None, 'batch_id': None}
    _save(run_dir / 'manifest.json', manifest)
    return run_dir


def _api(run_dir: Path) -> OpenAILLM:
    load_dotenv(Path(_manifest(run_dir)['root']) / '.env')
    return OpenAILLM()


def _check_requests(run_dir: Path, manifest: dict[str, Any]) -> None:
    data = read_sources(manifest['root'], manifest.get('dataset', HISTORICAL))
    if data['ids'] != manifest['all_ids']:
        raise RuntimeError('IDs das fontes mudaram.')
    if hashlib.sha256(template(data['root']).encode()).hexdigest() != manifest['template_sha256']:
        raise RuntimeError('Template mudou após preparo.')
    if _hash(run_dir / 'requests.jsonl') != manifest['request_sha256']:
        raise RuntimeError('JSONL mudou após preparo.')
    _validate_jsonl(run_dir / 'requests.jsonl', manifest['selected_ids'], _prompts(data, manifest['selected_ids']))


def submit_run(run_dir: str | Path) -> str:
    run_dir = Path(run_dir).resolve()
    m = _manifest(run_dir)
    if m.get('superseded_at'):
        raise RuntimeError('Tentativa substituída; prepare uma nova tentativa.')
    if m.get('model') != MODEL or m.get('reasoning_effort') != EFFORT:
        raise RuntimeError(f'Tentativa preparada para {m.get("model")}/{m.get("reasoning_effort")}; configuração atual: {MODEL}/{EFFORT}.')
    id_file = run_dir / f"categories_{m.get('dataset', HISTORICAL)}_batch_id.txt"
    if m.get('batch_id'):
        if id_file.exists() and id_file.read_text().strip() != m['batch_id']:
            raise RuntimeError('Batch ID diverge do manifesto.')
        id_file.write_text(m['batch_id'] + '\n')
        return m['batch_id']
    # Em versões anteriores, o estado era salvo antes do upload. Sem input_file_id,
    # a criação do batch ainda não podia ter sido chamada; é seguro retomar o upload.
    if m['status'] == 'submitting' and not m.get('input_file_id') and not id_file.exists():
        m['status'] = 'prepared'
        _save(run_dir / 'manifest.json', m)
    if m['status'] != 'prepared' or id_file.exists():
        raise RuntimeError('Submissão anterior incerta; reconcilie antes de reenviar.')
    _check_requests(run_dir, m)
    api = _api(run_dir)
    if not api.api_key and api.client is None:
        raise ValueError('OPENAI_API_KEY ausente.')
    uploaded = api.upload_batch_input_file(run_dir / 'requests.jsonl')
    m['input_file_id'] = uploaded.id; m['status'] = 'submitting'
    _save(run_dir / 'manifest.json', m)
    try:
        batch = api.create_batch(uploaded, batch_name=m['run_id'], batch_info_path=None)
    except Exception:
        m['status'] = 'submission_failed'; _save(run_dir / 'manifest.json', m)
        raise
    m['batch_id'], m['status'] = batch.id, batch.status
    _save(run_dir / 'manifest.json', m)
    id_file.write_text(batch.id + '\n')
    return batch.id


def batch_id(run_dir: str | Path) -> str:
    run_dir = Path(run_dir)
    m = _manifest(run_dir)
    path = run_dir / f"categories_{m.get('dataset', HISTORICAL)}_batch_id.txt"
    if not path.exists() or path.read_text().strip() != m.get('batch_id'):
        raise ValueError('Batch ID ausente ou divergente.')
    return m['batch_id']


def resume_run(run_dir: str | Path, supplied_batch_id: str) -> str:
    run_dir = Path(run_dir).resolve(); m = _manifest(run_dir)
    if m.get('batch_id') and m['batch_id'] != supplied_batch_id:
        raise ValueError('Batch ID diferente do manifesto.')
    remote = _api(run_dir).check_batch_status(supplied_batch_id, batch_info_path=None)
    if remote.input_file_id != m.get('input_file_id') or remote.endpoint != m['endpoint']:
        raise ValueError('Batch remoto não corresponde à tentativa.')
    m['batch_id'], m['status'] = supplied_batch_id, remote.status
    _save(run_dir / 'manifest.json', m)
    (run_dir / f"categories_{m.get('dataset', HISTORICAL)}_batch_id.txt").write_text(supplied_batch_id + '\n')
    return supplied_batch_id


def status_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir); remote = _api(run_dir).check_batch_status(batch_id(run_dir), batch_info_path=None)
    m = _manifest(run_dir); m['status'] = remote.status
    m['request_counts'] = remote.request_counts.model_dump() if remote.request_counts else None
    m['output_file_id'], m['error_file_id'] = remote.output_file_id, remote.error_file_id
    _save(run_dir / 'manifest.json', m)
    return {'status': remote.status, 'request_counts': m['request_counts']}


def supersede_cancelled_run(run_dir: str | Path, *, reason: str) -> dict[str, Any]:
    """Arquiva uma tentativa cancelada sem saídas para permitir novo modelo.

    Confere o estado remoto; a tentativa arquivada nunca pode ser reconciliada.
    """
    run_dir = Path(run_dir).resolve()
    m = _manifest(run_dir)
    if m.get('superseded_at'):
        return m
    if m.get('merged_at') or not m.get('batch_id') or not reason.strip():
        raise ValueError('Tentativa não elegível para substituição.')
    remote = _api(run_dir).check_batch_status(m['batch_id'], batch_info_path=None)
    counts = remote.request_counts.model_dump() if remote.request_counts else None
    if (remote.status not in {'cancelling', 'cancelled'} or not counts
        or counts.get('completed') != 0 or counts.get('failed') != 0
        or remote.output_file_id or remote.error_file_id):
        raise RuntimeError('Cancelamento remoto sem zero respostas ainda não foi confirmado.')
    m['status'] = remote.status
    m['request_counts'] = counts
    m['superseded_at'] = _now()
    m['superseded_reason'] = reason
    _save(run_dir / 'manifest.json', m)
    return m


def download_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir); state = status_run(run_dir)
    if state['status'] not in TERMINAL:
        raise RuntimeError('Batch ainda em andamento.')
    _api(run_dir).download_batch_files(batch_id(run_dir), run_dir / 'output.jsonl', run_dir / 'errors.jsonl')
    m = _manifest(run_dir); m['downloaded_at'] = _now()
    for name in ('output.jsonl', 'errors.jsonl'):
        if (run_dir / name).exists(): m[name + '_sha256'] = _hash(run_dir / name)
    _save(run_dir / 'manifest.json', m)
    return state


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists(): return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _category(item: dict[str, Any]) -> str:
    if item.get('error'): raise ValueError('erro de API')
    response = item.get('response') or {}
    if response.get('status_code') != 200: raise ValueError(f'HTTP {response.get("status_code")}')
    choices = (response.get('body') or {}).get('choices') or []
    if len(choices) != 1 or choices[0].get('finish_reason') != 'stop':
        raise ValueError('resposta ausente ou incompleta')
    message = choices[0].get('message') or {}
    if message.get('refusal'): raise ValueError('recusa')
    try: value = json.loads(message['content'])
    except (KeyError, TypeError, json.JSONDecodeError) as exc: raise ValueError('JSON inválido') from exc
    if not isinstance(value, dict) or set(value) != {'categoria'} or value['categoria'] not in CATEGORIES:
        raise ValueError('categoria fora do esquema')
    return value['categoria']


def merge_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir).resolve(); m = _manifest(run_dir)
    if m.get('superseded_at'):
        raise RuntimeError('Tentativa substituída; suas saídas não podem atualizar as fontes.')
    if m.get('merged_at'): return json.loads((run_dir / 'review.json').read_text(encoding='utf-8'))
    if m['status'] not in TERMINAL or not m.get('downloaded_at'):
        raise RuntimeError('Baixe o batch terminal antes do merge.')
    data = read_sources(m['root'], m.get('dataset', HISTORICAL)); _check_requests(run_dir, m)
    selected = set(m['selected_ids']); grouped: dict[str, list[dict[str, Any]]] = {}; unknown = []
    for item in _read_jsonl(run_dir / 'output.jsonl') + _read_jsonl(run_dir / 'errors.jsonl'):
        cid = item.get('custom_id')
        if cid not in selected: unknown.append(cid)
        else: grouped.setdefault(cid, []).append(item)
    accepted, failed = {}, {}
    for cid in m['selected_ids']:
        items = grouped.get(cid, [])
        if len(items) != 1: failed[cid] = 'resposta ausente' if not items else 'resposta duplicada'; continue
        try: accepted[cid] = _category(items[0])
        except ValueError as exc: failed[cid] = str(exc)
    if unknown: raise RuntimeError(f'IDs desconhecidos nas saídas: {unknown}')
    for row in data['csv_rows']:
        cid = row['question_id']
        if cid in accepted and row.get('categoria'): raise RuntimeError(f'Categoria já preenchida: {cid}')
    if accepted:
        _write_categories(data, accepted, run_dir, m)
    report = {'accepted': accepted, 'failed': failed, 'unknown_ids': unknown,
              'status': m['status'], 'pending_count': len(data['ids']) - sum(bool(r.get('categoria')) for r in read_sources(m['root'], m.get('dataset', HISTORICAL))['csv_rows'])}
    _save(run_dir / 'review.json', report)
    m = _manifest(run_dir); m['merged_at'] = _now(); m['accepted_count'] = len(accepted); m['failed_count'] = len(failed)
    _save(run_dir / 'manifest.json', m)
    return report


def _write_categories(data: dict[str, Any], accepted: dict[str, str], run_dir: Path, m: dict[str, Any]) -> None:
    root = data['root']; cp, xp = data['csv_path'], data['xlsx_path']
    snapshot_dir = root / 'data/provenance' / f"categories_{data['dataset']}" / m['run_id']
    snapshot_dir.mkdir(parents=True, exist_ok=False)
    ccopy, xcopy = snapshot_dir / 'before.csv', snapshot_dir / 'before.xlsx'
    shutil.copy2(cp, ccopy); shutil.copy2(xp, xcopy)
    m['snapshot_dir'] = str(snapshot_dir); m['before_sha256'] = {'csv': _hash(ccopy), 'xlsx': _hash(xcopy)}
    _save(run_dir / 'manifest.json', m)
    ct, xt = snapshot_dir / 'after.csv', snapshot_dir / 'after.xlsx'
    base_columns = tuple(data['csv_headers'])
    headers = list(base_columns)
    if 'categoria' not in headers:
        headers.append('categoria')
    category_col = headers.index('categoria') + 1
    with ct.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=headers); writer.writeheader()
        for row in data['csv_rows']:
            out = dict(row); out['categoria'] = accepted.get(row['question_id'], row.get('categoria') or '')
            writer.writerow(out)
    wb = load_workbook(xp); ws = wb['Sheet1']
    ws.cell(1, category_col, 'categoria')
    for i, row in enumerate(data['xlsx_rows'], 2):
        ws.cell(i, category_col, accepted.get(str(row['question_id']), row.get('categoria') or None))
    wb.save(xt); wb.close()
    # Conferir os dois arquivos preparados antes de tocar nas fontes.
    temp_data = {'csv_path': ct, 'xlsx_path': xt}
    ch, cr = _read_csv(temp_data['csv_path'], base_columns); xh, xr = _read_xlsx(temp_data['xlsx_path'], base_columns)
    if ch != headers or xh != headers or len(cr) != len(data['ids']) or len(xr) != len(data['ids']):
        raise RuntimeError('Arquivos temporários inválidos.')
    for oldc, newc, oldx, newx in zip(data['csv_rows'], cr, data['xlsx_rows'], xr):
        if any(oldc[k] != newc[k] for k in base_columns if k != 'categoria') or any(oldx[k] != newx[k] for k in base_columns if k != 'categoria'):
            raise RuntimeError('Campo de origem alterado durante a atualização.')
        if newc['categoria'] != (newx['categoria'] or '') or newc['categoria'] != accepted.get(oldc['question_id'], oldc.get('categoria') or ''):
            raise RuntimeError('Categorias divergentes entre formatos.')
    try:
        os.replace(ct, cp); os.replace(xt, xp)
    except Exception:
        shutil.copy2(ccopy, cp); shutil.copy2(xcopy, xp)
        raise
    m['after_sha256'] = {'csv': _hash(cp), 'xlsx': _hash(xp)}
    _save(snapshot_dir / 'provenance.json', {'run_id': m['run_id'], 'timestamp': _now(), 'accepted': accepted,
        'before': {'csv': str(ccopy), 'xlsx': str(xcopy), 'sha256': m['before_sha256']},
        'after': {'csv': str(cp), 'xlsx': str(xp), 'sha256': m['after_sha256']}})
    _save(run_dir / 'manifest.json', m)


def prepare_retry(previous_run: str | Path) -> Path:
    previous_run = Path(previous_run).resolve(); m = _manifest(previous_run)
    report = json.loads((previous_run / 'review.json').read_text(encoding='utf-8'))
    pending = [cid for cid in m['selected_ids'] if cid in report['failed']]
    if not pending: raise ValueError('Não há IDs falhos a reenviar.')
    return prepare_run(m['root'], selected_ids=pending, retry_of=previous_run, dataset=m.get('dataset', HISTORICAL))
