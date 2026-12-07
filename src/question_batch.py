"""Orquestração local e rastreável da geração de questões da Spec 2.

Nenhuma função faz chamadas à API até ``submit_run`` ou ``status_run``/
``download_run`` serem chamadas explicitamente.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from openpyxl import Workbook, load_workbook

from src.datasets import PILOT, prompts_dir, source_path
from src.llm_calls import OpenAILLM

REQUIRED = ('question ID', 'Revalida ID', 'original question', 'Original Answer', 'prompt')
QUESTION_SCHEMA = {
    'type': 'json_schema',
    'json_schema': {
        'name': 'new_question',
        'strict': True,
        'schema': {
            'type': 'object',
            'properties': {'question': {'type': 'string'}},
            'required': ['question'],
            'additionalProperties': False,
        },
    },
}
SHIFT1_PROMPT_NAME = 'New Revalida Prompts.xlsx'
MODEL = 'gpt-4.1'
TEMPERATURE = 0
OPTION_MARKER = re.compile(r'(?m)^([A-D])\)\s*')
ITALIC_MARKUP = re.compile(r'\*([^*\n]+)\*')
LINE_BREAK = re.compile(r'[ \t]*(?:\n[ \t]*)+')
TERMINAL = {'completed', 'failed', 'expired', 'cancelled'}
TARGET = {'A': 'B', 'B': 'C', 'C': 'D', 'D': 'A'}


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _save_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def _manifest(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))


def _save_manifest(run_dir: Path, manifest: dict[str, Any]) -> None:
    _save_json(run_dir / 'manifest.json', manifest)


def load_input(path: str | Path, sheet_name: str | int = 0) -> pd.DataFrame:
    path = Path(path).resolve()
    if path.suffix.lower() == '.xlsx':
        df = pd.read_excel(path, sheet_name=sheet_name, dtype={'question ID': str})
    elif path.suffix.lower() == '.csv':
        df = pd.read_csv(path, dtype={'question ID': str})
    else:
        raise ValueError('Entrada deve ser XLSX ou CSV.')
    return df


def alternatives(text: str) -> tuple[str, list[str]]:
    markers = list(OPTION_MARKER.finditer(text.replace('\r\n', '\n')))
    if [m.group(1) for m in markers] != list('ABCD'):
        raise ValueError('Alternativas A–D ausentes, repetidas ou fora de ordem.')
    normalized = text.replace('\r\n', '\n')
    stem = normalized[:markers[0].start()].strip()
    options = [normalized[m.end():markers[i + 1].start() if i < 3 else len(normalized)].strip()
               for i, m in enumerate(markers)]
    if not stem or any(not option for option in options):
        raise ValueError('Enunciado ou alternativa vazia.')
    return stem, options


def _alternative_text(text: str) -> str:
    """Ignore apenas marcadores Markdown de itálico ao comparar alternativas."""
    return ITALIC_MARKUP.sub(r'\1', text)


def alternatives_match(question: str, original: str) -> bool:
    """Match A–D in order, allowing italic markup and wrapped alternatives."""
    _, actual = alternatives(question)
    _, expected = alternatives(original)
    return all(_alternative_text(LINE_BREAK.sub(' ', a)) == _alternative_text(LINE_BREAK.sub(' ', b))
               for a, b in zip(actual, expected))


def validate_input(df: pd.DataFrame) -> list[str]:
    missing = [name for name in REQUIRED if name not in df.columns]
    if missing:
        raise ValueError(f'Colunas ausentes: {missing}')
    if df.empty:
        raise ValueError('Arquivo sem linhas.')
    ids: list[str] = []
    for row_no, row in df.iterrows():
        cid = row['question ID']
        original = row['original question']
        prompt = row['prompt']
        answer = row['Original Answer']
        if not isinstance(cid, str) or not cid.strip() or cid != cid.strip():
            raise ValueError(f'question ID inválido na linha {row_no + 2}.')
        if cid in ids:
            raise ValueError(f'question ID duplicado: {cid}')
        if not isinstance(original, str) or not original.strip():
            raise ValueError(f'Questão original vazia: {cid}')
        if answer not in TARGET:
            raise ValueError(f'Original Answer inválida: {cid}')
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(f'Prompt vazio: {cid}')
        alternatives(original)
        if (not prompt.startswith('Você é um especialista em educação médica e docente '
                                  'com experiência na elaboração de questões para a prova Revalida.\n\n')
                or f'Considerando a\u00a0 seguinte questão original:\n{original}' not in prompt
                or 'Garanta a validade do novo enunciado.' not in prompt
                or 'Retorne somente um JSON válido' not in prompt
                or '{"question":' not in prompt
                or f'alternativa correta seja {TARGET[answer]}' not in prompt):
            raise ValueError(f'Prompt incompatível com a Spec 1: {cid}')
        ids.append(cid)
    return ids


def prepare_run(input_path: str | Path, *, project_root: str | Path,
                sheet_name: str | int = 0, selected_ids: list[str] | None = None,
                retry_of: str | Path | None = None) -> Path:
    root = Path(project_root).resolve()
    path = Path(input_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError('A entrada deve estar dentro do projeto.')
    df = load_input(path, sheet_name)
    ids = validate_input(df)
    if selected_ids is None:
        selected_ids = ids
    if not selected_ids or len(selected_ids) != len(set(selected_ids)) or not set(selected_ids) <= set(ids):
        raise ValueError('Seleção de IDs vazia, duplicada ou desconhecida.')
    selected_ids = [cid for cid in ids if cid in set(selected_ids)]
    if 'correct_question' in df.columns:
        raise ValueError('Cabeçalho antigo correct_question; renomeie para correct_answer.')
    if 'New Question' in df.columns or 'correct_answer' in df.columns:
        for _, row in df[df['question ID'].isin(selected_ids)].iterrows():
            if pd.notna(row.get('New Question')) or pd.notna(row.get('correct_answer')):
                raise ValueError(f'ID já preenchido não pode ser reenviado: {row["question ID"]}')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    cohort = PILOT if path == prompts_dir(root, PILOT) / SHIFT1_PROMPT_NAME else ''
    run_dir = root / 'data/batches' / cohort / path.stem / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    subset = df.set_index('question ID').loc[selected_ids]
    prompts = subset['prompt'].tolist()
    api = OpenAILLM()
    jsonl_path = api.create_jsonl_batch_file(
        MODEL, TEMPERATURE, prompts, file_path=run_dir / 'requests.jsonl',
        custom_ids=selected_ids, response_format=QUESTION_SCHEMA,
    )
    checked = api.validate_jsonl_batch_file(
        jsonl_path, expected_ids=selected_ids, model=MODEL,
        temperature=TEMPERATURE, response_format=QUESTION_SCHEMA,
    )
    manifest = {
        'run_id': run_id, 'retry_of': str(retry_of) if retry_of else None,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'input_path': str(path), 'input_sha256': _hash(path),
        'sheet_name': sheet_name if path.suffix.lower() == '.xlsx' else None,
        'columns': list(df.columns), 'row_count': len(df), 'selected_ids': selected_ids,
        'spec_1': 'Spec 1.md — template versão 2', 'model': MODEL, 'temperature': TEMPERATURE,
        'max_completion_tokens': None, 'response_format': QUESTION_SCHEMA,
        'openai_sdk_version': version('openai'),
        'jsonl_sha256': _hash(jsonl_path), 'jsonl_bytes': checked['bytes'],
        'request_count': checked['count'], 'status': 'prepared',
        'input_file_id': None, 'batch_id': None,
    }
    if cohort:
        manifest.update(dataset=PILOT, generation_version='shift1',
                        sample_sha256=_hash(source_path(root, PILOT)))
    _save_manifest(run_dir, manifest)
    return run_dir


def _api(run_dir: Path) -> OpenAILLM:
    manifest = _manifest(run_dir)
    root = Path(manifest['input_path'])
    while root.name != 'data' and root != root.parent:
        root = root.parent
    project = root.parent if root.name == 'data' else run_dir.parents[3]
    load_dotenv(project / '.env')
    return OpenAILLM()


def submit_run(run_dir: str | Path) -> str:
    run_dir = Path(run_dir)
    manifest = _manifest(run_dir)
    id_path = run_dir / f'{Path(manifest["input_path"]).stem}_batch_id.txt'
    if manifest.get('batch_id'):
        if not id_path.exists():
            id_path.write_text(manifest['batch_id'] + '\n', encoding='utf-8')
        return manifest['batch_id']
    if id_path.exists():
        raise RuntimeError('TXT de batch ID existe sem registro no manifesto; revisar antes de enviar.')
    if manifest['status'] in {'submitting', 'submission_failed'}:
        raise RuntimeError('Submissão interrompida; reconciliar com a OpenAI antes de tentar novamente.')
    if manifest['status'] != 'prepared':
        raise RuntimeError(f'Execução não está preparada para envio: {manifest["status"]}')
    path = run_dir / 'requests.jsonl'
    if _hash(Path(manifest['input_path'])) != manifest['input_sha256']:
        raise RuntimeError('Planilha alterada após o preparo; crie uma nova execução para enviar.')
    if _hash(path) != manifest['jsonl_sha256']:
        raise RuntimeError('JSONL foi alterado após o preparo.')
    api = _api(run_dir)
    if not api.api_key and api.client is None:
        raise ValueError('OPENAI_API_KEY ausente. Adicione a chave ao .env antes do envio.')
    api.validate_jsonl_batch_file(path, expected_ids=manifest['selected_ids'],
        model=manifest['model'], temperature=manifest['temperature'],
        response_format=manifest['response_format'])
    manifest['status'] = 'submitting'
    _save_manifest(run_dir, manifest)
    uploaded = api.upload_batch_input_file(path)
    manifest['input_file_id'] = uploaded.id
    _save_manifest(run_dir, manifest)
    try:
        batch = api.create_batch(uploaded, batch_name=run_dir.name, batch_info_path=None)
    except Exception:
        manifest['status'] = 'submission_failed'
        _save_manifest(run_dir, manifest)
        raise
    manifest['batch_id'] = batch.id
    manifest['status'] = batch.status
    _save_manifest(run_dir, manifest)
    id_path.write_text(batch.id + '\n', encoding='utf-8')
    return batch.id


def batch_id(run_dir: str | Path) -> str:
    run_dir = Path(run_dir)
    manifest = _manifest(run_dir)
    path = run_dir / f'{Path(manifest["input_path"]).stem}_batch_id.txt'
    if not path.exists():
        raise FileNotFoundError('TXT com batch ID não encontrado.')
    value = path.read_text(encoding='utf-8').strip()
    if not value or value != manifest.get('batch_id'):
        raise ValueError('Batch ID diverge do manifesto.')
    return value


def resume_run(run_dir: str | Path, supplied_batch_id: str) -> str:
    """Reconecta uma tentativa a um batch conhecido após interrupção local."""
    run_dir = Path(run_dir)
    manifest = _manifest(run_dir)
    if manifest.get('batch_id') and manifest['batch_id'] != supplied_batch_id:
        raise ValueError('O batch ID informado diverge do manifesto.')
    remote = _api(run_dir).check_batch_status(supplied_batch_id, batch_info_path=None)
    if (remote.input_file_id != manifest.get('input_file_id')
            or remote.endpoint != OpenAILLM.BATCH_ENDPOINT):
        raise ValueError('O batch remoto não corresponde à entrada desta execução.')
    manifest['batch_id'] = supplied_batch_id
    manifest['status'] = remote.status
    _save_manifest(run_dir, manifest)
    path = run_dir / f'{Path(manifest["input_path"]).stem}_batch_id.txt'
    path.write_text(supplied_batch_id + '\n', encoding='utf-8')
    return supplied_batch_id


def status_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    remote = _api(run_dir).check_batch_status(batch_id(run_dir), batch_info_path=None)
    manifest = _manifest(run_dir)
    manifest['status'] = remote.status
    manifest['output_file_id'] = remote.output_file_id
    manifest['error_file_id'] = remote.error_file_id
    manifest['request_counts'] = (remote.request_counts.model_dump()
                                  if remote.request_counts else None)
    _save_manifest(run_dir, manifest)
    return {'status': remote.status, 'request_counts': manifest['request_counts'],
            'errors': [e.model_dump() for e in remote.errors.data] if remote.errors else [],
            'output_file_id': remote.output_file_id, 'error_file_id': remote.error_file_id}


def download_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    info = status_run(run_dir)
    if info['status'] not in TERMINAL:
        raise RuntimeError(f'Batch ainda em execução: {info["status"]}')
    remote = _api(run_dir).download_batch_files(
        batch_id(run_dir), run_dir / 'output.jsonl', run_dir / 'errors.jsonl')
    manifest = _manifest(run_dir)
    manifest['status'] = remote.status
    manifest['downloaded_at'] = datetime.now(timezone.utc).isoformat()
    for name in ('output.jsonl', 'errors.jsonl'):
        path = run_dir / name
        if path.exists():
            manifest[name + '_sha256'] = _hash(path)
    _save_manifest(run_dir, manifest)
    return info


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    items = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f'{path.name}: JSON inválido na linha {number}') from exc
        if not isinstance(item, dict):
            raise ValueError(f'{path.name}: objeto esperado na linha {number}')
        items.append(item)
    return items


def _response_question(item: dict[str, Any], original: str) -> str:
    if item.get('error'):
        error = item['error']
        code = error.get('code') if isinstance(error, dict) else None
        raise ValueError(f'erro de API: {code}' if code else 'erro de API')
    response = item.get('response') or {}
    if response.get('status_code') != 200:
        raise ValueError(f'HTTP {response.get("status_code")}')
    choices = (response.get('body') or {}).get('choices') or []
    if not choices or choices[0].get('finish_reason') != 'stop':
        raise ValueError('resposta interrompida ou ausente')
    message = choices[0].get('message') or {}
    if message.get('refusal'):
        raise ValueError('recusa')
    content = message.get('content')
    if not isinstance(content, str):
        raise ValueError('conteúdo ausente')
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError('JSON inválido') from exc
    if not isinstance(parsed, dict) or set(parsed) != {'question'} or not isinstance(parsed['question'], str):
        raise ValueError('esquema JSON inválido')
    question = parsed['question']
    if not alternatives_match(question, original):
        raise ValueError('alternativa alterada')
    return question


def _output_path(manifest: dict[str, Any]) -> Path:
    source = Path(manifest['input_path'])
    return source if source.suffix.lower() == '.xlsx' else source.with_suffix('.xlsx')


def merge_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = _manifest(run_dir)
    if manifest.get('merged_at'):
        return json.loads((run_dir / 'review.json').read_text(encoding='utf-8'))
    source = Path(manifest['input_path'])
    if _hash(source) != manifest['input_sha256']:
        raise RuntimeError('Entrada mudou após o preparo; merge interrompido.')
    if manifest['status'] not in TERMINAL:
        raise RuntimeError('Baixe o batch terminado antes do merge.')
    if not manifest.get('downloaded_at'):
        raise RuntimeError('Saídas brutas ainda não foram recuperadas.')
    df = load_input(source, manifest['sheet_name'] or 0)
    validate_input(df)
    original_by_id = df.set_index('question ID')['original question'].to_dict()
    selected = set(manifest['selected_ids'])
    grouped: dict[str, list[dict[str, Any]]] = {}
    unknown: list[str] = []
    for item in _read_jsonl(run_dir / 'output.jsonl') + _read_jsonl(run_dir / 'errors.jsonl'):
        cid = item.get('custom_id')
        if cid not in selected:
            unknown.append(str(cid))
            continue
        grouped.setdefault(cid, []).append(item)
    accepted: dict[str, str] = {}
    failed: dict[str, str] = {}
    for cid in manifest['selected_ids']:
        responses = grouped.get(cid, [])
        if len(responses) != 1:
            if responses:
                failed[cid] = 'resposta duplicada'
            elif manifest['status'] == 'expired':
                failed[cid] = 'batch expirado sem resposta'
            else:
                failed[cid] = 'resposta ausente'
            continue
        try:
            accepted[cid] = _response_question(responses[0], original_by_id[cid])
        except ValueError as exc:
            failed[cid] = str(exc)
    destination = _output_path(manifest)
    if destination.exists() and destination != source:
        raise RuntimeError('XLSX de destino já existe; selecione esse XLSX como entrada.')
    if destination.exists():
        snapshot = run_dir / 'before_merge.xlsx'
        shutil.copy2(destination, snapshot)
        manifest['snapshot_sha256'] = _hash(snapshot)
        workbook = load_workbook(destination)
        ws = workbook[manifest['sheet_name']] if isinstance(manifest['sheet_name'], str) else workbook.worksheets[manifest['sheet_name'] or 0]
    else:
        workbook = Workbook()
        ws = workbook.active
        for col, name in enumerate(df.columns, 1):
            ws.cell(1, col, name)
        for row_no, values in enumerate(df.itertuples(index=False, name=None), 2):
            for col, value in enumerate(values, 1):
                ws.cell(row_no, col, None if pd.isna(value) else value)
    headers = {cell.value: cell.column for cell in ws[1]}
    for name in ('New Question', 'correct_answer'):
        if name not in headers:
            col = ws.max_column + 1
            ws.cell(1, col, name)
            headers[name] = col
    seen_rows: set[str] = set()
    for row_no in range(2, ws.max_row + 1):
        raw_id = ws.cell(row_no, headers['question ID']).value
        cid = str(raw_id) if raw_id is not None else None
        if cid not in selected:
            continue
        seen_rows.add(cid)
        if cid not in accepted:
            continue
        new_cell = ws.cell(row_no, headers['New Question'])
        answer_cell = ws.cell(row_no, headers['correct_answer'])
        if new_cell.value not in (None, '') or answer_cell.value not in (None, ''):
            raise RuntimeError(f'Linha já preenchida: {cid}')
        new_cell.value = accepted[cid]
        new_cell.data_type = 's'
        answer = df.loc[df['question ID'] == cid, 'Original Answer'].iloc[0]
        answer_cell.value = TARGET[answer]
    if seen_rows != selected:
        raise RuntimeError('IDs do lote não encontrados no XLSX.')
    temp = destination.with_name(f'{destination.stem}.{uuid.uuid4().hex}.writing.xlsx')
    try:
        workbook.save(temp)
        if _hash(source) != manifest['input_sha256']:
            raise RuntimeError('Entrada mudou durante o merge.')
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    report = {'accepted': list(accepted), 'failed': failed, 'unknown_ids': unknown,
              'output_path': str(destination), 'batch_status': manifest['status']}
    _save_json(run_dir / 'review.json', report)
    manifest['output_path'] = str(destination)
    manifest['output_sha256'] = _hash(destination)
    manifest['merged_at'] = datetime.now(timezone.utc).isoformat()
    manifest['accepted_count'] = len(accepted)
    manifest['failed_count'] = len(failed)
    _save_manifest(run_dir, manifest)
    return report


def prepare_retry(previous_run: str | Path, *, project_root: str | Path) -> Path:
    previous_run = Path(previous_run)
    report = json.loads((previous_run / 'review.json').read_text(encoding='utf-8'))
    if not report['failed']:
        raise ValueError('Não há itens falhos para reenviar.')
    source = Path(report['output_path'])
    df = load_input(source)
    indexed = df.set_index('question ID')
    ids = []
    for cid in report['failed']:
        if cid not in indexed.index:
            raise ValueError(f'ID falho ausente do XLSX: {cid}')
        row = indexed.loc[cid]
        if pd.isna(row.get('New Question')) and pd.isna(row.get('correct_answer')):
            ids.append(cid)
    if not ids:
        raise ValueError('Todos os itens falhos já foram preenchidos.')
    return prepare_run(source, project_root=project_root, selected_ids=ids,
                       retry_of=previous_run)
