"""Campanha sequencial e retomável de respostas pelo NVIDIA NIM hospedado."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from dotenv import load_dotenv

from src import answer_batch as batch, answer_reuse
from src.answer_campaign import PILOT_VERSIONS, VERSIONS, _selected, selection_suffix, validate_teacher_campaign
from src.datasets import HISTORICAL, check_dataset, current_dataset
from src.llm_calls import NvidiaNIMLLM
from src.model_paths import (claim_model_folder, migrated_equivalent, migrated_path,
                             model_name)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha_text(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.writing')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'JSON inválido: {path}')
    return value


def _slug(model: str) -> str:
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]*', model) or '..' in model:
        raise ValueError('MODEL_ID NIM inválido.')
    return model_name(model)


def campaign_path(root: str | Path, *, model: str, replicate_id: str | None = None,
                  versions: tuple[str, ...] | None = None, dataset: str | None = None) -> Path:
    dataset = current_dataset(root, dataset)
    selected = _selected(versions, dataset)
    if replicate_id is not None and not batch.SAFE_NAME.fullmatch(replicate_id):
        raise ValueError('REPLICATE_ID inválido.')
    cohort = selection_suffix(selected)
    suffix = cohort + (f'__{replicate_id}' if replicate_id else '')
    return Path(root).resolve() / 'data/results' / dataset / _slug(model) / f'nim_campaign{suffix}.json'


def _artifact_dir(root: Path, model: str, replicate_id: str | None, dataset: str) -> Path:
    return root / 'data/batches/answers-nim' / (dataset if dataset != HISTORICAL else '') / _slug(model) / (replicate_id or 'default')


def _result_path(root: Path, model: str, version: str, dataset: str = HISTORICAL) -> Path:
    slug = _slug(model)
    return root / 'data/results' / dataset / slug / f'{slug}_{version}.xlsx'


def _attempt_dir(root: Path, registry: dict[str, Any], version: str, cid: str) -> Path:
    # O nome da pasta não depende de caracteres especiais nem de conteúdo médico do ID.
    folder = _artifact_dir(root, registry['model'], registry['replicate_id'], registry.get('dataset', HISTORICAL))
    revision = registry['versions'][version].get('attempt_revision')
    return folder / (revision or '') / version / _sha_text(cid)[:24]


def _schema(version: str) -> dict[str, Any]:
    return batch.answer_schema(version)


def parse_response(text: Any, *, version: str, finish_reason: str | None,
                   refusal: str | None = None) -> tuple[str, str]:
    if refusal:
        raise ValueError('recusa do modelo')
    if finish_reason != 'stop':
        raise ValueError(f'conclusão não normal: {finish_reason}')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('resposta vazia')
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f'JSON inválido: {exc.msg}') from exc
    if not isinstance(value, dict) or set(value) != {'answer', 'justification'}:
        raise ValueError('JSON deve ter somente answer e justification')
    allowed = set(_schema(version)['json_schema']['schema']['properties']['answer']['enum'])
    if not isinstance(value['answer'], str) or value['answer'] not in allowed:
        raise ValueError('alternativa fora do conjunto da versão')
    if not isinstance(value['justification'], str) or not value['justification'].strip():
        raise ValueError('justification vazia')
    return value['answer'], value['justification']


def _config(*, model: str, base_url: str, replicate_id: str | None,
            temperature: float, max_tokens: int, seed: int | None,
            max_attempts: int, enable_thinking: bool | None,
            max_workers: int) -> dict[str, Any]:
    if not isinstance(model, str) or '/' not in model:
        raise ValueError('Use o ID completo do modelo NIM, incluindo o fornecedor.')
    _slug(model)
    if not base_url.startswith(('https://', 'http://localhost:', 'http://127.0.0.1:')):
        raise ValueError('URL do NIM inválida.')
    if not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
        raise ValueError('Temperatura inválida.')
    if not isinstance(max_tokens, int) or max_tokens < 1:
        raise ValueError('max_tokens inválido.')
    if seed is not None and (not isinstance(seed, int) or seed < 0):
        raise ValueError('seed inválida.')
    if not isinstance(max_attempts, int) or max_attempts < 1:
        raise ValueError('max_attempts inválido.')
    if enable_thinking is not None and not isinstance(enable_thinking, bool):
        raise ValueError('enable_thinking inválido.')
    if not isinstance(max_workers, int) or not 1 <= max_workers <= 8:
        raise ValueError('max_workers deve estar entre 1 e 8.')
    return {'provider': 'nvidia_nim', 'model': model, 'base_url': base_url.rstrip('/'),
            'replicate_id': replicate_id, 'temperature': temperature,
            'max_tokens': max_tokens, 'seed': seed, 'max_attempts': max_attempts,
            'enable_thinking': enable_thinking, 'max_workers': max_workers,
            'response_format': 'json_schema', 'sheet_name': 'Questions'}


def _validate_runtime_profile(config: dict[str, Any]) -> None:
    if (config['model'] == 'nvidia/nemotron-3.5-lightning-30b-a3b'
            and config.get('enable_thinking') is None):
        raise ValueError('Nemotron 3.5 Lightning exige enable_thinking explícito neste fluxo; '
                         'omitir a opção ativa raciocínio implícito e pode truncar o JSON.')


def prepare_campaign(root: str | Path, *, model: str, replicate_id: str | None = None,
                     base_url: str = NvidiaNIMLLM.DEFAULT_BASE_URL,
                     temperature: float = 0, max_tokens: int = 512,
                     seed: int | None = None, max_attempts: int = 4,
                     enable_thinking: bool | None = None,
                     max_workers: int = 1,
                     versions: tuple[str, ...] | None = None, dataset: str | None = None,
                     incremental: bool = False) -> Path:
    root = Path(root).resolve()
    dataset = current_dataset(root, dataset)
    selected = _selected(versions, dataset)
    config = _config(model=model, base_url=base_url, replicate_id=replicate_id,
                     temperature=temperature, max_tokens=max_tokens, seed=seed,
                     max_attempts=max_attempts, enable_thinking=enable_thinking,
                     max_workers=max_workers)
    _validate_runtime_profile(config)
    path = campaign_path(root, model=model, replicate_id=replicate_id,
                         versions=tuple(v for v, _ in selected), dataset=dataset)
    claim_model_folder(path.parent, model)
    entries = validate_teacher_campaign(root, versions=tuple(v for v, _ in selected), dataset=dataset)
    previous = None
    retired = {}
    if path.exists():
        saved = _read(path)
        saved_config = saved.get('config', {})
        normalized = {**saved_config, 'enable_thinking': saved_config.get('enable_thinking'),
                      'max_workers': saved_config.get('max_workers', 1)}
        if normalized != config:
            raise RuntimeError('Configuração diferente da campanha NIM existente; use outra réplica.')
        if (incremental and dataset != HISTORICAL
                and any(saved['versions'][v]['input_sha256'] != entry['input_sha256']
                        for v, entry in entries.items())):
            previous = saved
        else:
            _checked(path)
            return path
    for existing_path in path.parent.glob('nim_campaign*.json'):
        if existing_path == path:
            continue
        existing = _read(existing_path)
        overlap = set(existing.get('versions', {})) & {version for version, _ in selected}
        if overlap and incremental and dataset != HISTORICAL and set(existing['versions']) <= set(entries):
            old_config = existing.get('config', {})
            normalized = {**old_config, 'enable_thinking': old_config.get('enable_thinking'),
                          'max_workers': old_config.get('max_workers', 1)}
            if normalized == config and existing.get('model') == model:
                retired[existing_path] = existing
                continue
        if overlap:
            raise RuntimeError(f'Já existe campanha NIM para {model} nas versões '
                               f'{sorted(overlap)}: {existing_path}. '
                               'O XLSX consolidado é único por modelo e versão da prova.')
    for version, _ in selected:
        destination = _result_path(root, model, version, dataset)
        if not (incremental and dataset != HISTORICAL) and batch.existing_results(destination.parent, model, version):
            raise RuntimeError(f'Resultado existente para {version} neste modelo: {destination}. '
                               'O XLSX consolidado é único por modelo e versão da prova.')
        entry = entries[version]
        if incremental and dataset != HISTORICAL:
            if destination.is_file() and not any(
                    version in prior['versions'] for prior in
                    ([previous] if previous else []) + list(retired.values())):
                raise RuntimeError(f'Resultado existente sem campanha compatível: {destination}.')
            source = batch.load_input(entry['input_path'])
            reused, provenance = answer_reuse.collect(
                root, destination, source, version, model,
                history=replicate_id is None, nim_config=config)
            predecessors = ([previous] if previous else []) + list(retired.values())
            for prior in predecessors:
                prior_entry = prior['versions'].get(version)
                if not prior_entry:
                    continue
                for cid, prompt_hash in entry['prompt_sha256'].items():
                    if prior_entry['prompt_sha256'].get(cid) == prompt_hash:
                        answer = prior_entry.get('reused_answers', {}).get(cid)
                        answer = answer or _accepted(_attempts(root, prior, version, cid), version)
                        if answer and cid not in reused:
                            reused[cid] = list(answer)
            entry.update(reused_answers=reused, reuse=provenance,
                         attempt_revision=entry['input_sha256'],
                         previous_result=answer_reuse.snapshot(root, destination))
        entries[version]['output_path'] = str(destination)
        entries[version]['schema_sha256'] = _sha_text(json.dumps(_schema(version), sort_keys=True))
    registry = {'schema_version': 1, 'created_at': _now(), 'project_root': str(root),
                'model': model, 'replicate_id': replicate_id, 'config': config,
                'versions': entries, 'dataset': dataset}
    if previous:
        registry['previous_registry'] = answer_reuse.snapshot(root, path)
    if retired:
        registry['merged_registries'] = [answer_reuse.snapshot(root, p) for p in retired]
    _atomic_json(path, registry)
    _checked(path)
    for previous_path in retired:
        previous_path.unlink()
    return path


def _checked(path: str | Path) -> tuple[Path, dict[str, Any], dict[str, pd.DataFrame]]:
    path = Path(path).resolve()
    registry = _read(path)
    dataset = check_dataset(registry.get('dataset', HISTORICAL))
    selected = _selected(tuple(registry.get('versions', {})), dataset)
    if registry.get('schema_version') != 1:
        raise RuntimeError('Registro NIM incompatível.')
    root = Path(registry['project_root']).resolve()
    config = registry['config']
    expected = _config(model=registry['model'], base_url=config['base_url'],
                       replicate_id=registry['replicate_id'], temperature=config['temperature'],
                       max_tokens=config['max_tokens'], seed=config['seed'],
                       max_attempts=config['max_attempts'],
                       enable_thinking=config.get('enable_thinking'),
                       max_workers=config.get('max_workers', 1))
    normalized = {**config, 'enable_thinking': config.get('enable_thinking'),
                  'max_workers': config.get('max_workers', 1)}
    if normalized != expected or path != campaign_path(root, model=registry['model'],
                                                   replicate_id=registry['replicate_id'],
                                                   versions=tuple(v for v, _ in selected), dataset=dataset):
        raise RuntimeError('Configuração ou localização do registro NIM divergente.')
    current = validate_teacher_campaign(root, versions=tuple(v for v, _ in selected), dataset=dataset)
    frames: dict[str, pd.DataFrame] = {}
    for version, filename in selected:
        saved = registry['versions'][version]
        observed = current[version]
        for key in ('row_count', 'ids', 'prompt_sha256'):
            if saved.get(key) != observed[key]:
                raise RuntimeError(f'{version}: prova, IDs ou prompts alterados desde o preparo.')
        old_source = Path(saved['input_path'])
        new_source = Path(observed['input_path'])
        same_source = all(saved.get(key) == observed[key]
                          for key in ('filename', 'input_path', 'input_sha256'))
        migrated_source = (old_source.name == saved['filename']
                           and migrated_path(root, old_source) == new_source
                           and migrated_equivalent(root, old_source, saved['input_sha256'],
                                                   new_source, observed['input_sha256']))
        if not (same_source or migrated_source):
            raise RuntimeError(f'{version}: prova alterada desde o preparo.')
        if saved.get('schema_sha256') != _sha_text(json.dumps(_schema(version), sort_keys=True)):
            raise RuntimeError(f'{version}: esquema de resposta alterado.')
        if migrated_path(root, saved.get('output_path')) != _result_path(root, registry['model'], version, dataset):
            raise RuntimeError(f'{version}: destino divergente.')
        frames[version] = batch.load_input(observed['input_path'])
    return path, registry, frames


def _attempts(root: Path, registry: dict[str, Any], version: str, cid: str) -> list[dict[str, Any]]:
    folder = _attempt_dir(root, registry, version, cid)
    records: list[dict[str, Any]] = []
    for number, file in enumerate(sorted(folder.glob('*.json')), start=1):
        if file.name != f'{number:04d}.json':
            raise RuntimeError(f'Tentativas fora de sequência: {folder}')
        record = _read(file)
        if (record.get('version') != version or record.get('question_id') != cid
                or record.get('attempt') != number
                or record.get('prompt_sha256') != registry['versions'][version]['prompt_sha256'][cid]
                or record.get('model') != registry['model']):
            raise RuntimeError(f'Tentativa vinculada à prova, ID ou modelo errado: {file}')
        records.append(record)
    if sum(bool(record.get('accepted')) for record in records) > 1:
        raise RuntimeError(f'Resposta duplicada para {version}/{cid}.')
    return records


def _accepted(records: list[dict[str, Any]], version: str) -> tuple[str, str] | None:
    valid = [record for record in records if record.get('accepted')]
    if not valid:
        return None
    record = valid[0]
    answer = parse_response(record['text'], version=version,
                            finish_reason=record['finish_reason'], refusal=record.get('refusal'))
    if [*answer] != [record.get('answer'), record.get('justification')]:
        raise RuntimeError('Resposta salva diverge do JSON bruto.')
    return answer


def report(path: str | Path) -> dict[str, Any]:
    _, registry, _ = _checked(path)
    root = Path(registry['project_root'])
    return {version: _version_summary(root, registry, version) for version in registry['versions']}


def _version_summary(root: Path, registry: dict[str, Any], version: str) -> dict[str, Any]:
    entry = registry['versions'][version]
    pending, exhausted, accepted = [], [], 0
    active_run = entry.get('active_run_id')
    for cid in entry['ids']:
        records = _attempts(root, registry, version, cid)
        current_records = [record for record in records
                           if record.get('run_id') == active_run] if active_run else records
        if cid in entry.get('reused_answers', {}) or _accepted(records, version):
            accepted += 1
        elif len(current_records) >= registry['config']['max_attempts']:
            exhausted.append(cid)
        else:
            pending.append(cid)
    return {'total': len(entry['ids']), 'accepted': accepted,
            'pending': pending, 'exhausted': exhausted,
            'output_path': str(migrated_path(root, entry['output_path']))}


def _systemic(exc: Exception) -> bool:
    import openai
    return isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError,
                            openai.NotFoundError, openai.BadRequestError))


def _call_one(client: NvidiaNIMLLM, registry: dict[str, Any], version: str,
              cid: str, prompt: str, number: int) -> tuple[dict[str, Any], Exception | None]:
    entry = registry['versions'][version]
    response: Any = None
    error: Exception | None = None
    started = time.monotonic()
    try:
        response = client.create_chat_completion(
            model=registry['model'], prompt=prompt, response_format=_schema(version),
            temperature=registry['config']['temperature'],
            max_tokens=registry['config']['max_tokens'], seed=registry['config']['seed'],
            enable_thinking=registry['config'].get('enable_thinking'))
    except Exception as exc:
        error = exc
    record: dict[str, Any] = {
        'attempt': number, 'timestamp': _now(), 'version': version,
        'question_id': cid, 'model': registry['model'],
        'prompt_sha256': entry['prompt_sha256'][cid],
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'text': None, 'finish_reason': None, 'refusal': None,
        'answer': None, 'justification': None, 'accepted': False,
        'error': None,
    }
    if error is not None:
        record['error'] = {'type': type(error).__name__,
                           'message': str(error).replace(client.api_key or '\0', '<redacted>'),
                           'status_code': getattr(error, 'status_code', None),
                           'retry_after': getattr(getattr(error, 'response', None), 'headers', {}).get('retry-after')}
    else:
        try:
            choice = response.choices[0]
            record['text'] = choice.message.content
            record['finish_reason'] = choice.finish_reason
            record['refusal'] = getattr(choice.message, 'refusal', None)
            record['response_model'] = getattr(response, 'model', None)
            record['response_id'] = getattr(response, 'id', None)
            usage = getattr(response, 'usage', None)
            record['usage'] = usage.model_dump() if hasattr(usage, 'model_dump') else None
            answer, justification = parse_response(record['text'], version=version,
                                                   finish_reason=record['finish_reason'],
                                                   refusal=record['refusal'])
            record['answer'], record['justification'] = answer, justification
            record['accepted'] = True
        except (IndexError, AttributeError, TypeError, ValueError) as exc:
            record['error'] = {'type': type(exc).__name__, 'message': str(exc)}
    return record, error


def _retry_after_seconds(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        seconds = float(value)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            seconds = (deadline - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return 0.0
    return max(0.0, seconds) if math.isfinite(seconds) else 0.0


def run_pass(path: str | Path, *, client: NvidiaNIMLLM | None = None,
             max_items: int | None = None,
             requests_per_minute: int | None = None,
             on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    if max_items is not None and (not isinstance(max_items, int) or max_items < 1):
        raise ValueError('max_items deve ser positivo.')
    if requests_per_minute is not None and (
            type(requests_per_minute) is not int or requests_per_minute < 1):
        raise ValueError('requests_per_minute deve ser um inteiro positivo.')
    interval = 60 / requests_per_minute if requests_per_minute else 0.0
    next_start = 0.0
    rate_limit_streak = 0
    path, registry, frames = _checked(path)
    root = Path(registry['project_root'])
    _validate_runtime_profile(registry['config'])
    if client is None:
        load_dotenv(root / '.env')
        client = NvidiaNIMLLM(base_url=registry['config']['base_url'])
        if not client.api_key:
            raise ValueError('NVIDIA_NIM_KEY ausente no .env.')
    if isinstance(client, NvidiaNIMLLM):
        client._client()  # Inicializa o cliente antes de compartilhar o pool HTTP entre threads.
    count = 0
    workers = registry['config'].get('max_workers', 1)
    run_id = uuid.uuid4().hex
    for version in registry['versions']:
        entry = registry['versions'][version]
        entry['active_run_id'] = run_id
        registry['updated_at'] = _now()
        _atomic_json(path, registry)
        prompts = dict(zip(entry['ids'], frames[version]['prompt']))
        candidates: list[tuple[str, int]] = []
        for cid in entry['ids']:
            attempts = _attempts(root, registry, version, cid)
            run_attempts = [record for record in attempts if record.get('run_id') == run_id]
            if (cid in entry.get('reused_answers', {}) or _accepted(attempts, version)
                    or len(run_attempts) >= registry['config']['max_attempts']):
                continue
            candidates.append((cid, len(attempts) + 1))
        if max_items is not None:
            candidates = candidates[:max_items - count]
        fatal: tuple[str, Exception] | None = None
        truncation_streak = 0
        repeated_truncation = False
        with ThreadPoolExecutor(max_workers=workers) as pool:
            iterator = iter(candidates)
            pending = {}
            remaining = len(candidates)

            while remaining or pending:
                can_submit = (remaining and len(pending) < workers
                              and fatal is None and not repeated_truncation
                              and rate_limit_streak < 5)
                delay = max(0.0, next_start - time.monotonic())
                if can_submit and not delay and not any(future.done() for future in pending):
                    cid, number = next(iterator)
                    next_start = time.monotonic() + interval
                    future = pool.submit(_call_one, client, registry, version, cid,
                                         prompts[cid], number)
                    pending[future] = (cid, number)
                    remaining -= 1
                    continue
                if not pending:
                    if not can_submit:
                        break
                    time.sleep(delay)
                    continue
                done, _ = wait(pending, timeout=delay if can_submit else None,
                               return_when=FIRST_COMPLETED)
                for future in done:
                    cid, number = pending.pop(future)
                    record, error = future.result()
                    record['run_id'] = run_id
                    folder = _attempt_dir(root, registry, version, cid)
                    _atomic_json(folder / f'{number:04d}.json', record)
                    registry['versions'][version]['progress'] = _version_summary(root, registry, version)
                    registry['updated_at'] = _now()
                    _atomic_json(path, registry)
                    count += 1
                    cooldown = None
                    if requests_per_minute is not None and rate_limit_streak < 5:
                        failure = record['error'] or {}
                        if failure.get('status_code') == 429:
                            rate_limit_streak += 1
                            if rate_limit_streak < 5:
                                cooldown = max(2 ** rate_limit_streak,
                                               _retry_after_seconds(failure.get('retry_after')))
                                next_start = max(next_start, time.monotonic() + cooldown)
                        elif error is None:
                            rate_limit_streak = 0
                    if on_progress is not None:
                        on_progress({'version': version, 'question_id': cid, 'attempt': number,
                                     'accepted': record['accepted'], 'error': record['error'],
                                     'cooldown_seconds': cooldown,
                                     'progress': registry['versions'][version]['progress']})
                    if error is not None and _systemic(error) and fatal is None:
                        fatal = (cid, error)
                    truncation_streak = (truncation_streak + 1
                                         if record['finish_reason'] == 'length' else 0)
                    if truncation_streak >= 3:
                        repeated_truncation = True
        if fatal is not None:
            cid, error = fatal
            raise RuntimeError(f'{version}/{cid}: erro sistêmico NIM; veja tentativa salva.') from error
        if repeated_truncation:
            raise RuntimeError(f'{version}: três respostas consecutivas foram truncadas; '
                               'interrompida a submissão de novos itens. Verifique '
                               'enable_thinking e max_tokens antes de criar outra réplica.')
        if rate_limit_streak >= 5:
            raise RuntimeError(f'{version}: cinco respostas HTTP 429 sem sucesso da API entre elas. '
                               'Tentativas salvas. Aguarde antes de retomar a mesma campanha.')
        # Cada prova é fechada assim que todos os seus itens são válidos.
        if _version_summary(root, registry, version)['accepted'] == len(entry['ids']):
            consolidate_version(path, version)
        if max_items is not None and count >= max_items:
            return report(path)
    return report(path)


def consolidate_version(path: str | Path, version: str) -> Path:
    _, registry, frames = _checked(path)
    if version not in registry['versions']:
        raise ValueError('Versão desconhecida.')
    root = Path(registry['project_root'])
    entry = registry['versions'][version]
    answers = {}
    for cid in entry['ids']:
        accepted = entry.get('reused_answers', {}).get(cid) or _accepted(_attempts(root, registry, version, cid), version)
        if accepted is None:
            raise RuntimeError(f'{version}: prova incompleta; falta {cid}.')
        answers[cid] = accepted
    source = frames[version]
    output = source.drop(columns=['categoria'], errors='ignore').copy()
    output['answer'] = [answers[cid][0] for cid in entry['ids']]
    output['justification'] = [answers[cid][1] for cid in entry['ids']]
    output['Version'] = version
    if 'categoria' in source.columns:
        output['categoria'] = source['categoria'].values
    destination = migrated_path(root, entry['output_path'])
    if destination.exists():
        existing = pd.read_excel(destination, sheet_name='Questions', dtype={'question ID': str})
        if existing.equals(output):
            return destination
        prior = entry.get('previous_result')
        if not prior or batch._hash(destination) != prior['sha256']:
            raise RuntimeError(f'{version}: resultado existente diverge das tentativas.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.stem + '.' + uuid.uuid4().hex + '.writing.xlsx')
    try:
        with pd.ExcelWriter(temporary, engine='openpyxl') as writer:
            output.to_excel(writer, sheet_name='Questions', index=False)
            writer.sheets['Questions'].column_dimensions['H'].width = 16
            writer.sheets['Questions'].column_dimensions['I'].width = 18
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def consolidate_ready(path: str | Path) -> dict[str, Any]:
    summary = report(path)
    for version, item in summary.items():
        if item['accepted'] == item['total']:
            consolidate_version(path, version)
    return report(path)
