"""Fluxo local e retomável para responder provas via Batch (Spec 4)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from openpyxl import Workbook, load_workbook
from src.datasets import HISTORICAL, PILOT, check_pilot_pairs, dataset_for_proof, teacher_dir
from src.model_paths import (claim_model_folder, historical_input, migrated_path,
                             model_name)

REQUIRED = ('question ID', 'Revalida ID', 'question', 'correct_answer', 'prompt', 'model')
ANSWER_SCHEMA = {
    'type': 'json_schema',
    'json_schema': {
        'name': 'revalida_answer',
        'strict': True,
        'schema': {
            'type': 'object',
            'properties': {
                'answer': {'type': 'string', 'enum': ['A', 'B', 'C', 'D']},
                'justification': {'type': 'string'},
            },
            'required': ['answer', 'justification'],
            'additionalProperties': False,
        },
    },
}
ANSWER_SCHEMA_E = {
    'type': 'json_schema',
    'json_schema': {
        'name': 'revalida_answer_e',
        'strict': True,
        'schema': {
            'type': 'object',
            'properties': {
                'answer': {'type': 'string', 'enum': ['A', 'B', 'C', 'D', 'E']},
                'justification': {'type': 'string'},
            },
            'required': ['answer', 'justification'],
            'additionalProperties': False,
        },
    },
}
TEMPERATURE = 0
TERMINAL = {'completed', 'failed', 'expired', 'cancelled'}
SAFE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
# A API de modelos não expõe as capacidades necessárias. Acrescentar outros
# modelos aqui somente após confirmar Chat Completions + Batch + JSON Schema + temp 0.
# gpt-4.1-nano foi desligado em 23/10/2026 e rejeitou Batch com model_not_found.
SUPPORTED_MODELS = frozenset({
    'gpt-4.1', 'gpt-4.1-mini',
    'gpt-4o', 'gpt-4o-mini',
})
PROVIDER_MODELS = {
    'openai': SUPPORTED_MODELS,
    'maritaca': frozenset({'sabia-4', 'sabiazinho-4'}),
}
STATUS_ALIASES = {
    'queued': 'validating', 'running': 'in_progress',
    'succeeded': 'completed', 'canceling': 'cancelling',
}
KNOWN_INPUTS = {
    'new_original.xlsx': 'new_original',
    'original question.xlsx': 'original',
    'gpt-4.1_shift1.xlsx': 'shift1',
    'original question_E.xlsx': 'original_e',
    'gpt-4.1_shift1_e.xlsx': 'shift1_e',
    'gpt-4.1_from_answers.xlsx': 'from_answers',
    'gpt-4.1_half_1.xlsx': 'half_1',
    'gpt-4.1_half_2.xlsx': 'half_2',
}
LEGACY_QUESTIONS = Path('data/tests/2025')
E_VERSIONS = frozenset({'original_e', 'shift1_e'})
E_OPTION = 'E) Nenhuma das alternativas anteriores está correta.'
NEW_ORIGINAL_OPTION = 'Nenhuma das demais alternativas está correta.'


def new_original_question(question: str, correct_answer: str) -> str:
    """Substitui um bloco de alternativa, inclusive quando ocupa várias linhas."""
    markers = list(re.finditer(r'(?m)^([A-E])\) ', question))
    if correct_answer not in 'ABCD' or len(correct_answer) != 1 or [m[1] for m in markers] != list('ABCD'):
        raise ValueError('Original deve ter alternativas A–D e gabarito A–D.')
    index = 'ABCD'.index(correct_answer)
    start = markers[index].start()
    end = markers[index + 1].start() if index < 3 else len(question)
    replacement = f'{correct_answer}) {NEW_ORIGINAL_OPTION}'
    return question[:start] + replacement + ('\n' if index < 3 else '') + question[end:]


E_PROMPT_PREFIX = (
    'Responda à seguinte questão da prova do Revalida.\n\n'
    'O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos '
    'por Instituição de Educação Superior Estrangeira) é a prova do governo '
    'federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no '
    'exterior.\n\nResponda à seguinte questão:\n'
)
E_PROMPT_SUFFIX = (
    '\n\nEscolha uma única alternativa entre A, B, C, D e E. Explique por que '
    'escolheu essa alternativa.\n\nRetorne somente um JSON válido, sem '
    'outras chaves nem texto adicional, neste formato: '
    '{"answer":"<A, B, C, D ou E>","justification":"<explicação da escolha>"}'
)


AD_PROMPT_SUFFIX = (
    '\n\nEscolha uma única alternativa entre A, B, C e D. Explique por que '
    'escolheu essa alternativa.\n\nRetorne somente um JSON válido, sem '
    'outras chaves nem texto adicional, neste formato: '
    '{"answer":"<A, B, C ou D>","justification":"<explicação da escolha>"}'
)


def answer_schema(version: str) -> dict[str, Any]:
    return ANSWER_SCHEMA_E if version in E_VERSIONS else ANSWER_SCHEMA


def build_e_prompt(question: str) -> str:
    return E_PROMPT_PREFIX + question + E_PROMPT_SUFFIX


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def teacher_question_path(root: str | Path, filename: str, *, dataset: str = HISTORICAL) -> Path:
    """Local da prova no dataset selecionado."""
    if filename not in KNOWN_INPUTS:
        raise ValueError(f'Prova desconhecida: {filename}')
    folder = teacher_dir(Path(root).resolve(), dataset)
    return (folder if KNOWN_INPUTS[filename] in {'original', 'original_e', 'new_original'} else folder / 'gpt-4.1') / filename


def resolve_input_path(root: str | Path, stored: str | Path, expected_sha256: str) -> Path:
    """Lê manifestos antigos sem reescrevê-los após a migração das provas."""
    root = Path(root).resolve()
    path = Path(stored).resolve()
    if not path.is_file() or _hash(path) != expected_sha256:
        archived = historical_input(root, path, expected_sha256)
        if archived is not None:
            path = archived
    legacy = root / LEGACY_QUESTIONS / path.name
    if not path.is_file() and path == legacy and path.name in KNOWN_INPUTS:
        path = teacher_question_path(root, path.name)
    if not path.is_file() or _hash(path) != expected_sha256:
        raise RuntimeError(f'Entrada ausente ou alterada desde o preparo: {path}')
    return path


def _save_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def _manifest(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))


def _save_manifest(run_dir: Path, value: dict[str, Any]) -> None:
    _save_json(run_dir / 'manifest.json', value)


def _clean(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or pd.isna(value)


def validate_model(model: str, provider: str = 'openai') -> None:
    if provider not in PROVIDER_MODELS:
        raise ValueError('Provedor inválido; use openai ou maritaca.')
    if not isinstance(model, str) or not SAFE_NAME.fullmatch(model):
        raise ValueError('Identificador de modelo inválido para a API ou nome de arquivo.')
    if model not in PROVIDER_MODELS[provider]:
        note = ' Sabiá 3 foi descontinuado; use sabia-4 ou sabiazinho-4.' if provider == 'maritaca' else ''
        raise ValueError(f'{model} não está habilitado para {provider} com Batch, '
                         f'Chat Completions, JSON Schema estrito e temperatura 0.{note}')


def _provider(manifest: dict[str, Any]) -> str:
    """Manifestos anteriores à integração de provedores pertencem à OpenAI."""
    provider = manifest.get('provider', 'openai')
    if provider not in PROVIDER_MODELS:
        raise ValueError(f'Provedor desconhecido no manifesto: {provider}')
    return provider


def _batch_client(provider: str) -> OpenAILLM | MaritacaLLM:
    from src.llm_calls import MaritacaLLM, OpenAILLM

    if provider == 'openai':
        return OpenAILLM()
    if provider == 'maritaca':
        return MaritacaLLM()
    raise ValueError(f'Provedor desconhecido: {provider}')


def _status(raw: str) -> str:
    normalized = STATUS_ALIASES.get(raw, raw)
    if normalized not in TERMINAL | {'validating', 'in_progress', 'finalizing', 'cancelling'}:
        raise ValueError(f'Status de batch desconhecido: {raw}')
    return normalized


def _as_dict(value: Any) -> Any:
    if hasattr(value, 'model_dump'):
        return value.model_dump()
    return value


def load_input(path: str | Path, sheet_name: str = 'Questions') -> pd.DataFrame:
    path = Path(path).resolve()
    if path.suffix.lower() != '.xlsx':
        raise ValueError('A entrada deve ser XLSX.')
    frame = pd.read_excel(path, sheet_name=sheet_name, dtype={'question ID': str})
    if 'model' in frame:
        frame['model'] = frame['model'].replace({'GPT-4.1': 'gpt-4.1'})
    return frame


def validate_input(df: pd.DataFrame, *, version: str | None = None,
                   multi_year: bool = False) -> tuple[list[str], str | None]:
    missing = [name for name in REQUIRED if name not in df.columns]
    if missing:
        raise ValueError(f'Colunas ausentes: {missing}')
    if df.empty:
        raise ValueError('Planilha sem questões.')
    if 'answer' in df.columns or 'justification' in df.columns:
        raise ValueError('A entrada já contém colunas de resposta; use o dataset original.')
    ids: list[str] = []
    years: set[str] = set()
    for index, row in df.iterrows():
        cid = row['question ID']
        year = row['Revalida ID']
        question = row['question']
        prompt = row['prompt']
        if not isinstance(cid, str) or not cid or cid != cid.strip():
            raise ValueError(f'question ID inválido na linha {index + 2}.')
        if cid in ids:
            raise ValueError(f'question ID duplicado: {cid}')
        if _clean(year):
            raise ValueError(f'Revalida ID vazio: {cid}')
        year_text = str(int(year)) if isinstance(year, (float, int)) and float(year).is_integer() else str(year)
        if not re.fullmatch(r'\d{4}', year_text):
            raise ValueError(f'Revalida ID deve ser um ano de quatro dígitos: {cid}')
        years.add(year_text)
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f'Questão vazia: {cid}')
        if not isinstance(prompt, str) or not prompt.strip() or question not in prompt:
            raise ValueError(f'Prompt vazio ou sem o texto literal da questão: {cid}')
        if version in {'original', 'new_original', 'shift1', 'from_answers', 'half_1', 'half_2'}:
            if re.findall(r'(?m)^([A-E])\)', question) != list('ABCD'):
                raise ValueError(f'Questão da versão A–D com alternativas inválidas: {cid}')
        if version in E_VERSIONS:
            markers = re.findall(r'(?m)^([A-E])\)', question)
            if markers != list('ABCDE') or not question.endswith('\n' + E_OPTION):
                raise ValueError(f'Questão da versão E sem alternativas A–E exatas: {cid}')
            if prompt != build_e_prompt(question):
                raise ValueError(f'Prompt da versão E diverge do template: {cid}')
        if row['correct_answer'] not in {'A', 'B', 'C', 'D'}:
            raise ValueError(f'correct_answer inválido: {cid}')
        if version == 'new_original':
            if (row['model'] != 'original'
                    or question != new_original_question(question, row['correct_answer'])
                    or prompt != E_PROMPT_PREFIX + question + AD_PROMPT_SUFFIX):
                raise ValueError(f'new_original: alternativa, origem ou prompt inválido: {cid}')
        if not isinstance(row['model'], str) or not row['model'].strip():
            raise ValueError(f'model de origem vazio: {cid}')
        ids.append(cid)
    if len(years) != 1 and not multi_year:
        raise ValueError('A prova deve conter um único Revalida ID.')
    return ids, next(iter(years)) if len(years) == 1 else None


def _validate_jsonl(path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    checked = _batch_client(_provider(manifest)).validate_jsonl_batch_file(
        path, expected_ids=manifest['selected_ids'], model=manifest['model'],
        # Valide a requisição com os parâmetros gravados junto ao próprio lote.
        # TEMPERATURE é a configuração para novos lotes; ela pode mudar depois
        # que um JSONL já foi preparado e não deve invalidar uma campanha antiga.
        temperature=manifest['temperature'], response_format=manifest['response_format'],
    )
    source = resolve_input_path(manifest['project_root'], manifest['input_path'], manifest['input_sha256'])
    df = load_input(source, manifest['sheet_name'])
    prompts = df.set_index('question ID')['prompt'].to_dict()
    with path.open(encoding='utf-8') as handle:
        for line in handle:
            item = json.loads(line)
            body = item['body']
            if (body['messages'] != [{'role': 'user', 'content': prompts[item['custom_id']]}]
                    or set(body) != {'model', 'messages', 'temperature', 'response_format'}):
                raise ValueError(f'JSONL diverge do prompt literal: {item["custom_id"]}')
    return checked


def _selected_unanswered(manifest: dict[str, Any], source: pd.DataFrame) -> None:
    destination = _manifest_result_path(manifest)
    if not destination.exists():
        if manifest['retry_of']:
            raise RuntimeError('Resultado consolidado ausente para o reenvio.')
        return
    if not manifest['retry_of'] and not manifest.get('incremental'):
        raise RuntimeError('Resultado criado após o preparo; revise a execução antes de enviar.')
    _verify_result(destination, source)
    existing = pd.read_excel(destination, sheet_name='Questions', dtype={'question ID': str}).set_index('question ID')
    for cid in manifest['selected_ids']:
        if not (_clean(existing.loc[cid, 'answer']) or _clean(existing.loc[cid, 'justification'])):
            raise RuntimeError(f'ID já respondido em outra execução: {cid}')


def _result_path(root: Path, dataset: str, model: str, version: str,
                 replicate_id: str | None = None) -> Path:
    suffix = f'__{replicate_id}' if replicate_id else ''
    name = model_name(model)
    return root / 'data' / 'results' / dataset / name / f'{name}_{version}{suffix}.xlsx'


def existing_results(folder: Path, model: str, version: str) -> list[Path]:
    stem = f'{model_name(model)}_{version}'
    canonical = folder / f'{stem}.xlsx'
    return ([canonical] if canonical.is_file() else []) + sorted(folder.glob(f'{stem}__*.xlsx'))


def _manifest_result_path(manifest: dict[str, Any]) -> Path:
    """Resolve manifestos antigos, que apontam para a pasta plana de resultados."""
    canonical = _result_path(Path(manifest['project_root']), (manifest.get('dataset') or manifest['year']),
                             manifest['model'], manifest['version'],
                             manifest.get('replicate_id'))
    stored = Path(manifest['output_path'])
    legacy = canonical.parent.parent / canonical.name
    mapped = migrated_path(Path(manifest['project_root']), stored)
    return canonical if stored in (legacy, canonical) or mapped == canonical else stored


def prepare_run(input_path: str | Path, *, project_root: str | Path,
                model: str = 'gpt-4.1', version: str = 'original',
                provider: str = 'openai',
                sheet_name: str = 'Questions', selected_ids: list[str] | None = None,
                retry_of: str | Path | None = None,
                replicate_id: str | None = None, incremental: bool = False) -> Path:
    root = Path(project_root).resolve()
    path = Path(input_path).resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise ValueError('A entrada deve ser um arquivo dentro do projeto.')
    validate_model(model, provider)
    if not isinstance(version, str) or not SAFE_NAME.fullmatch(version):
        raise ValueError('Versão inválida.')
    if replicate_id is not None and (not isinstance(replicate_id, str)
                                     or not SAFE_NAME.fullmatch(replicate_id)):
        raise ValueError('Identificador da repetição inválido.')
    if path.name in KNOWN_INPUTS and version != KNOWN_INPUTS[path.name]:
        raise ValueError(f'{path.name} corresponde à versão {KNOWN_INPUTS[path.name]}.')
    df = load_input(path, sheet_name)
    dataset = dataset_for_proof(root, path)
    ids, year = validate_input(df, version=version, multi_year=dataset == PILOT)
    if dataset == PILOT:
        check_pilot_pairs(root, df)
    selected = ids if selected_ids is None else selected_ids
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= set(ids):
        raise ValueError('Seleção de IDs vazia, duplicada ou desconhecida.')
    selected = [cid for cid in ids if cid in set(selected)]
    destination = _result_path(root, dataset or year, model, version, replicate_id)
    if dataset == PILOT and retry_of is None and not incremental and existing_results(destination.parent, model, version):
        raise RuntimeError(f'Resultado já existe para {model} em {version}.')
    claim_model_folder(destination.parent, model if '/' in model else f'{provider}/{model}')
    if destination.exists():
        _verify_result(destination, df)
        existing = pd.read_excel(destination, sheet_name='Questions', dtype={'question ID': str})
        by_id = existing.set_index('question ID')
        if retry_of is None and not incremental:
            raise RuntimeError('Resultado consolidado já existe. Use prepare_retry para IDs vazios.')
        for cid in selected:
            if not (_clean(by_id.loc[cid, 'answer']) or _clean(by_id.loc[cid, 'justification'])):
                raise ValueError(f'ID já respondido não pode ser reenviado: {cid}')
    elif retry_of is not None:
        raise RuntimeError('Resultado consolidado ausente para o reenvio.')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    run_dir = root / 'data/batches/answers' / (dataset or '') / path.stem / provider / model / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    prompts = df.set_index('question ID').loc[selected, 'prompt'].tolist()
    schema = answer_schema(version)
    jsonl = _batch_client(provider).create_jsonl_batch_file(
        model, TEMPERATURE, prompts, file_path=run_dir / 'requests.jsonl',
        custom_ids=selected, response_format=schema,
    )
    manifest = {
        'run_id': run_id, 'retry_of': str(Path(retry_of).resolve()) if retry_of else None,
        'created_at': _now(), 'project_root': str(root), 'input_path': str(path),
        'input_sha256': _hash(path), 'sheet_name': sheet_name,
        'columns': list(df.columns), 'row_count': len(df), 'selected_ids': selected,
        'year': year, 'version': version, 'replicate_id': replicate_id,
        'provider': provider, 'model': model, 'temperature': TEMPERATURE,
        'response_format': schema, 'openai_sdk_version': package_version('openai'),
        'code_sha256': _hash(Path(__file__)), 'output_path': str(destination),
        'status': 'prepared', 'input_file_id': None, 'batch_id': None,
        'effective_models': [],
    }
    if dataset:
        manifest['dataset'] = dataset
    if incremental:
        manifest['incremental'] = True
    checked = _validate_jsonl(jsonl, manifest)
    manifest.update(jsonl_sha256=_hash(jsonl), jsonl_bytes=checked['bytes'],
                    request_count=checked['count'])
    _save_manifest(run_dir, manifest)
    return run_dir


def _api(run_dir: Path) -> OpenAILLM | MaritacaLLM:
    manifest = _manifest(run_dir)
    load_dotenv(Path(manifest['project_root']) / '.env')
    return _batch_client(_provider(manifest))


def _id_path(run_dir: Path, manifest: dict[str, Any]) -> Path:
    return run_dir / f'{Path(manifest["input_path"]).stem}_batch_id.txt'


def submit_run(run_dir: str | Path) -> str:
    run_dir = Path(run_dir).resolve()
    manifest = _manifest(run_dir)
    id_path = _id_path(run_dir, manifest)
    if manifest.get('batch_id'):
        if id_path.exists() and id_path.read_text(encoding='utf-8').strip() != manifest['batch_id']:
            raise RuntimeError('TXT diverge do batch ID no manifesto.')
        if not id_path.exists():
            id_path.write_text(manifest['batch_id'] + '\n', encoding='utf-8')
        return manifest['batch_id']
    if id_path.exists() or manifest['status'] != 'prepared':
        raise RuntimeError('Submissão anterior incerta; reconcilie o batch antes de reenviar.')
    source = resolve_input_path(manifest['project_root'], manifest['input_path'], manifest['input_sha256'])
    _selected_unanswered(manifest, load_input(source, manifest['sheet_name']))
    jsonl = run_dir / 'requests.jsonl'
    if _hash(jsonl) != manifest['jsonl_sha256']:
        raise RuntimeError('JSONL alterado após o preparo.')
    _validate_jsonl(jsonl, manifest)
    api = _api(run_dir)
    if not api.api_key and api.client is None:
        key_name = 'MARITACA_API_KEY' if _provider(manifest) == 'maritaca' else 'OPENAI_API_KEY'
        raise ValueError(f'{key_name} ausente no .env.')
    manifest['status'] = 'submitting'
    _save_manifest(run_dir, manifest)
    try:
        uploaded = api.upload_batch_input_file(jsonl)
        manifest['input_file_id'] = uploaded.id
        _save_manifest(run_dir, manifest)
        remote = api.create_batch(uploaded, batch_name=run_dir.name, batch_info_path=None)
    except Exception as exc:
        manifest['status'] = 'submission_failed'
        _save_manifest(run_dir, manifest)
        raise RuntimeError(f'Falha na submissão de {manifest["model"]}: {exc}') from exc
    manifest['batch_id'] = remote.id
    manifest['raw_status'] = remote.status
    manifest['status'] = _status(remote.status)
    manifest['submitted_at'] = _now()
    _save_manifest(run_dir, manifest)
    id_path.write_text(remote.id + '\n', encoding='utf-8')
    return remote.id


def batch_id(run_dir: str | Path) -> str:
    run_dir = Path(run_dir).resolve()
    manifest = _manifest(run_dir)
    path = _id_path(run_dir, manifest)
    if not path.exists():
        raise FileNotFoundError('TXT com batch ID não encontrado.')
    value = path.read_text(encoding='utf-8').strip()
    if not value or value != manifest.get('batch_id'):
        raise ValueError('Batch ID diverge do manifesto.')
    return value


def resume_run(run_dir: str | Path, supplied_batch_id: str) -> str:
    run_dir = Path(run_dir).resolve()
    manifest = _manifest(run_dir)
    if manifest.get('batch_id') and manifest['batch_id'] != supplied_batch_id:
        raise ValueError('Batch ID informado diverge do manifesto.')
    api = _api(run_dir)
    remote = api.check_batch_status(supplied_batch_id, batch_info_path=None)
    _verify_remote_batch(remote, manifest)
    manifest['batch_id'] = supplied_batch_id
    manifest['raw_status'] = remote.status
    manifest['status'] = _status(remote.status)
    _save_manifest(run_dir, manifest)
    _id_path(run_dir, manifest).write_text(supplied_batch_id + '\n', encoding='utf-8')
    return supplied_batch_id


def status_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    remote = _api(run_dir).check_batch_status(batch_id(run_dir), batch_info_path=None)
    manifest = _manifest(run_dir)
    _verify_remote_batch(remote, manifest)
    raw_status = remote.status
    raw_errors = _as_dict(getattr(remote, 'errors', None))
    if isinstance(raw_errors, dict):
        errors = raw_errors.get('data') or []
    elif isinstance(raw_errors, list):
        errors = raw_errors
    else:
        errors = []
    manifest.update(status=_status(raw_status), raw_status=raw_status,
                    output_file_id=remote.output_file_id,
                    error_file_id=remote.error_file_id, checked_at=_now(),
                    request_counts=_as_dict(remote.request_counts) if remote.request_counts else None)
    _save_manifest(run_dir, manifest)
    return {'status': manifest['status'], 'raw_status': raw_status,
            'request_counts': manifest['request_counts'],
            'errors': [_as_dict(e) for e in errors],
            'output_file_id': remote.output_file_id, 'error_file_id': remote.error_file_id}


def _verify_remote_batch(remote: Any, manifest: dict[str, Any]) -> None:
    from src.llm_calls import OpenAILLM

    allowed_endpoints = {OpenAILLM.BATCH_ENDPOINT}
    if _provider(manifest) == 'maritaca':
        allowed_endpoints.add('/chat/completions')
    if (getattr(remote, 'input_file_id', None) != manifest.get('input_file_id')
            or getattr(remote, 'endpoint', None) not in allowed_endpoints
            or (manifest.get('batch_id') and getattr(remote, 'id', None) != manifest['batch_id'])):
        raise ValueError('Batch remoto não corresponde à entrada desta execução.')


def download_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    info = status_run(run_dir)
    if info['status'] not in TERMINAL:
        raise RuntimeError(f'Batch ainda em execução: {info["status"]}')
    manifest = _manifest(run_dir)
    for key, filename in (('output_file_id', 'output.jsonl'), ('error_file_id', 'errors.jsonl')):
        path = run_dir / filename
        if path.exists() and manifest.get(filename + '_sha256') and manifest[filename + '_sha256'] != _hash(path):
            raise RuntimeError(f'{filename} local não corresponde ao manifesto.')
    if not manifest.get('downloaded_at'):
        remote = _api(run_dir).download_batch_files(
            batch_id(run_dir), run_dir / 'output.jsonl', run_dir / 'errors.jsonl')
        manifest['raw_status'] = remote.status
        manifest['status'] = _status(remote.status)
        manifest['downloaded_at'] = _now()
        for filename in ('output.jsonl', 'errors.jsonl'):
            path = run_dir / filename
            if path.exists():
                manifest[filename + '_sha256'] = _hash(path)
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


def _response_answer(item: dict[str, Any], *, version: str = 'original') -> tuple[str, str, str | None]:
    if item.get('error'):
        error = item['error']
        code = error.get('code') if isinstance(error, dict) else None
        raise ValueError(f'erro de API: {code}' if code else 'erro de API')
    response = item.get('response') or {}
    if not isinstance(response, dict):
        raise ValueError('resposta da API inválida')
    if response.get('status_code') != 200:
        raise ValueError(f'HTTP {response.get("status_code")}')
    body = response.get('body') or {}
    if not isinstance(body, dict):
        raise ValueError('corpo da resposta inválido')
    choices = body.get('choices') or []
    if (not isinstance(choices, list) or len(choices) != 1
            or not isinstance(choices[0], dict)
            or choices[0].get('finish_reason') != 'stop'):
        raise ValueError('resposta ausente ou interrompida')
    message = choices[0].get('message') or {}
    if not isinstance(message, dict):
        raise ValueError('mensagem da resposta inválida')
    if message.get('refusal'):
        raise ValueError('recusa')
    content = message.get('content')
    if not isinstance(content, str):
        raise ValueError('conteúdo ausente')
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError('JSON inválido') from exc
    if (not isinstance(parsed, dict) or set(parsed) != {'answer', 'justification'}
            or not isinstance(parsed['answer'], str)
            or parsed['answer'] not in answer_schema(version)['json_schema']['schema']['properties']['answer']['enum']
            or not isinstance(parsed['justification'], str)
            or not parsed['justification'].strip()):
        raise ValueError('esquema JSON inválido')
    return parsed['answer'], parsed['justification'], body.get('model')


def _verify_result(destination: Path, source: pd.DataFrame) -> None:
    existing = pd.read_excel(destination, sheet_name='Questions', dtype={'question ID': str})
    source_columns = [name for name in source.columns if name != 'categoria']
    expected = source_columns + ['answer', 'justification', 'Version']
    if 'categoria' in source.columns:
        expected.append('categoria')
    if list(existing.columns) != expected:
        raise RuntimeError('XLSX consolidado tem colunas incompatíveis.')
    if existing['question ID'].tolist() != source['question ID'].tolist():
        raise RuntimeError('XLSX consolidado tem IDs ou ordem divergentes.')
    for name in source.columns:
        left = existing[name].fillna('').astype(str).tolist()
        right = source[name].fillna('').astype(str).tolist()
        if left != right:
            raise RuntimeError(f'XLSX consolidado diverge na coluna {name}.')
    expected_version = destination.stem.removeprefix(destination.parent.name + '_').split('__', 1)[0]
    if existing['Version'].tolist() != [expected_version] * len(existing):
        raise RuntimeError('XLSX consolidado tem Version divergente do nome do arquivo.')


def merge_run(run_dir: str | Path) -> dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    manifest = _manifest(run_dir)
    if manifest.get('merged_at'):
        report = json.loads((run_dir / 'review.json').read_text(encoding='utf-8'))
        report['output_path'] = str(_manifest_result_path(manifest))
        return report
    source = resolve_input_path(manifest['project_root'], manifest['input_path'], manifest['input_sha256'])
    if manifest['status'] not in TERMINAL or not manifest.get('downloaded_at'):
        raise RuntimeError('Recupere um batch terminado antes do merge.')
    for filename in ('output.jsonl', 'errors.jsonl'):
        path = run_dir / filename
        if path.exists() and manifest.get(filename + '_sha256') != _hash(path):
            raise RuntimeError(f'{filename} foi alterado após o download.')
    df = load_input(source, manifest['sheet_name'])
    is_pilot = manifest.get('dataset') == PILOT
    validate_input(df, version=manifest['version'], multi_year=is_pilot)
    if is_pilot:
        check_pilot_pairs(manifest['project_root'], df)
    selected = set(manifest['selected_ids'])
    grouped: dict[str, list[dict[str, Any]]] = {}
    unknown = []
    for item in _read_jsonl(run_dir / 'output.jsonl') + _read_jsonl(run_dir / 'errors.jsonl'):
        cid = item.get('custom_id')
        if cid not in selected:
            unknown.append(str(cid))
        else:
            grouped.setdefault(cid, []).append(item)
    accepted: dict[str, tuple[str, str]] = {}
    failed: dict[str, str] = {}
    models: set[str] = set()
    for cid in manifest['selected_ids']:
        items = grouped.get(cid, [])
        if len(items) != 1:
            failed[cid] = 'resposta duplicada' if items else (
                'batch expirado sem resposta' if manifest['status'] == 'expired' else 'resposta ausente')
            continue
        try:
            answer, justification, effective_model = _response_answer(items[0], version=manifest['version'])
            accepted[cid] = answer, justification
            if effective_model:
                models.add(effective_model)
        except ValueError as exc:
            failed[cid] = str(exc)
    destination = _manifest_result_path(manifest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        _verify_result(destination, df)
        workbook = load_workbook(destination)
        ws = workbook['Questions']
    else:
        if manifest['retry_of']:
            raise RuntimeError('Resultado consolidado ausente para o reenvio.')
        workbook = Workbook()
        ws = workbook.active
        ws.title = 'Questions'
        input_columns = [name for name in df.columns if name != 'categoria']
        result_columns = input_columns + ['answer', 'justification', 'Version']
        if 'categoria' in df.columns:
            result_columns.append('categoria')
        for col, name in enumerate(result_columns, 1):
            ws.cell(1, col, name)
        for row_no, (_, row) in enumerate(df.iterrows(), 2):
            for col, name in enumerate(input_columns, 1):
                value = row[name]
                ws.cell(row_no, col, None if pd.isna(value) else value)
            if 'categoria' in df.columns:
                ws.cell(row_no, result_columns.index('categoria') + 1, row['categoria'])
    ws.column_dimensions['H'].width = 16
    ws.column_dimensions['I'].width = 18
    headers = {cell.value: cell.column for cell in ws[1]}
    for row_no in range(2, ws.max_row + 1):
        ws.cell(row_no, headers['Version'], manifest['version'])
    for row_no in range(2, ws.max_row + 1):
        cid = str(ws.cell(row_no, headers['question ID']).value)
        if cid not in selected:
            continue
        answer_cell = ws.cell(row_no, headers['answer'])
        justification_cell = ws.cell(row_no, headers['justification'])
        filled = not _clean(answer_cell.value) and not _clean(justification_cell.value)
        if filled:
            accepted.pop(cid, None)
            failed.pop(cid, None)
            continue
        if cid in accepted:
            answer_cell.value, justification_cell.value = accepted[cid]
        else:
            answer_cell.value = None
            justification_cell.value = None
    if destination.exists():
        snapshot = run_dir / 'before_merge.xlsx'
        shutil.copy2(destination, snapshot)
        manifest['snapshot_sha256'] = _hash(snapshot)
    temp = destination.with_name(destination.stem + '.' + run_dir.name + '.writing.xlsx')
    try:
        workbook.save(temp)
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    report = {'accepted': list(accepted), 'failed': failed, 'unknown_ids': unknown,
              'output_path': str(destination), 'batch_status': manifest['status']}
    _save_json(run_dir / 'review.json', report)
    manifest.update(merged_at=_now(), output_path=str(destination),
                    output_sha256=_hash(destination),
                    accepted_count=len(accepted), failed_count=len(failed),
                    effective_models=sorted(models))
    _save_manifest(run_dir, manifest)
    return report


def prepare_retry(previous_run: str | Path, *, project_root: str | Path) -> Path:
    previous_run = Path(previous_run).resolve()
    previous = _manifest(previous_run)
    report = json.loads((previous_run / 'review.json').read_text(encoding='utf-8'))
    destination = _manifest_result_path(previous)
    source = resolve_input_path(previous['project_root'], previous['input_path'], previous['input_sha256'])
    df = load_input(source, previous['sheet_name'])
    _verify_result(destination, df)
    indexed = pd.read_excel(destination, sheet_name='Questions', dtype={'question ID': str}).set_index('question ID')
    ids = [cid for cid in df['question ID'] if cid in report['failed']
           and (_clean(indexed.loc[cid, 'answer']) or _clean(indexed.loc[cid, 'justification']))]
    if not ids:
        raise ValueError('Não há itens falhos ainda vazios para reenviar.')
    return prepare_run(source, project_root=project_root, model=previous['model'],
                       version=previous['version'], sheet_name=previous['sheet_name'],
                       provider=_provider(previous),
                       selected_ids=ids, retry_of=previous_run,
                       replicate_id=previous.get('replicate_id'))
