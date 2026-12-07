"""Orquestra campanhas de provas sem alterar o contrato de cada batch."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src import answer_batch as batch, answer_reuse
from src.datasets import HISTORICAL, PILOT, check_dataset, check_pilot_pairs, current_dataset
from src.model_paths import claim_model_folder, migrated_equivalent, migrated_path
from src.question_batch import alternatives_match


VERSIONS = (
    ('original', 'original question.xlsx'),
    ('original_e', 'original question_E.xlsx'),
    ('shift1', 'gpt-4.1_shift1.xlsx'),
    ('shift1_e', 'gpt-4.1_shift1_e.xlsx'),
    ('from_answers', 'gpt-4.1_from_answers.xlsx'),
)
PILOT_VERSIONS = VERSIONS[:2]
HALF_VERSIONS = (
    ('half_1', 'gpt-4.1_half_1.xlsx'),
    ('half_2', 'gpt-4.1_half_2.xlsx'),
)
ALL_VERSIONS = VERSIONS + HALF_VERSIONS
NEW_ORIGINAL_VERSIONS = (('new_original', 'new_original.xlsx'),)
ALLOWED_SELECTIONS = tuple(tuple(name for name, _ in group)
                           for group in (VERSIONS, HALF_VERSIONS, ALL_VERSIONS))


def _selected(versions: tuple[str, ...] | None, dataset: str = HISTORICAL) -> tuple[tuple[str, str], ...]:
    if check_dataset(dataset) == PILOT and versions is not None:
        catalog = ALL_VERSIONS + NEW_ORIGINAL_VERSIONS
        names = tuple(versions)
        if not names or len(set(names)) != len(names) or set(names) - dict(catalog).keys():
            raise ValueError('Seleção de versões do piloto vazia, duplicada ou desconhecida.')
        return tuple((v, dict(catalog)[v]) for v in names)
    if check_dataset(dataset) == PILOT:
        return PILOT_VERSIONS
    if versions is not None and 'new_original' in versions:
        raise ValueError('new_original pertence ao dataset sample_questions.')
    names = tuple(name for name, _ in VERSIONS) if versions is None else tuple(versions)
    if names not in ALLOWED_SELECTIONS:
        raise ValueError('Selecione as cinco versões históricas, o par half_1/half_2 ou as sete versões.')
    return tuple(pair for pair in ALL_VERSIONS if pair[0] in names)
AD_PROMPT_SUFFIX = batch.AD_PROMPT_SUFFIX


def selection_suffix(selected):
    if selected not in (VERSIONS, PILOT_VERSIONS, HALF_VERSIONS, ALL_VERSIONS):
        return '__' + '_'.join(version for version, _ in selected)
    return '' if selected in (VERSIONS, PILOT_VERSIONS) else ('__half' if selected == HALF_VERSIONS else '__all7')


def discover_versions(root: str | Path, dataset: str | None = None) -> tuple[str, ...]:
    """Detecta as provas conhecidas presentes; o preparo valida seu conteúdo."""
    dataset = current_dataset(root, dataset)
    catalog = ALL_VERSIONS + NEW_ORIGINAL_VERSIONS if dataset == PILOT else HALF_VERSIONS
    names = tuple(version for version, filename in catalog
                  if batch.teacher_question_path(root, filename, dataset=dataset).is_file())
    if not names:
        raise FileNotFoundError('Nenhuma prova conhecida disponível para responder.')
    return names


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding='utf-8'))


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    value['updated_at'] = _now()
    temporary = path.with_name(path.name + f'.{uuid.uuid4().hex[:8]}.writing')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def campaign_path(root: str | Path, *, model: str, provider: str = 'openai',
                  replicate_id: str | None = None,
                  versions: tuple[str, ...] | None = None, dataset: str | None = None) -> Path:
    dataset = current_dataset(root, dataset)
    selected = _selected(versions, dataset)
    batch.validate_model(model, provider)
    if replicate_id is not None and (not isinstance(replicate_id, str)
                                     or not batch.SAFE_NAME.fullmatch(replicate_id)):
        raise ValueError('REPLICATE_ID inválido.')
    folder = batch._result_path(Path(root).resolve(), dataset, model, 'original', replicate_id).parent
    cohort = selection_suffix(selected)
    suffix = cohort + (f'__{replicate_id}' if replicate_id else '')
    return folder / f'batches{suffix}.json'


def _preflight(root: Path, model: str, provider: str, replicate_id: str | None,
               sheet_name: str, selected: tuple[tuple[str, str], ...], dataset: str) -> dict[str, dict[str, Any]]:
    batch.validate_model(model, provider)
    rows = validate_teacher_campaign(root, sheet_name=sheet_name,
                                     versions=tuple(name for name, _ in selected), dataset=dataset)
    for version, _ in selected:
        destination = batch._result_path(root, dataset, model, version, replicate_id)
        if dataset == PILOT:
            occupied = batch.existing_results(destination.parent, model, version)
        else:
            occupied = [destination] if destination.exists() else []
        if occupied:
            raise RuntimeError(f'Resultado já existe para {version}: {occupied[0]}.')
        rows[version]['output_path'] = str(destination)
        rows[version]['runs'] = []
    return rows


def validate_teacher_campaign(root: str | Path, *, sheet_name: str = 'Questions',
                              versions: tuple[str, ...] | None = None, dataset: str | None = None) -> dict[str, dict[str, Any]]:
    """Valida as provas selecionadas e as compara com a prova original."""
    dataset = current_dataset(root, dataset)
    selected = _selected(versions, dataset)
    needed = {'original'} | {v for v, _ in selected}
    if 'shift1_e' in needed:
        needed.add('shift1')
    to_read = tuple(pair for pair in ALL_VERSIONS + NEW_ORIGINAL_VERSIONS if pair[0] in needed)
    root = Path(root).resolve()
    if sheet_name != 'Questions':
        raise ValueError('A campanha atual exige a aba Questions.')
    rows: dict[str, dict[str, Any]] = {}
    first_ids: list[str] | None = None
    first_revalida: list[str] | None = None
    frames = {}
    for version, filename in to_read:
        source = batch.teacher_question_path(root, filename, dataset=dataset)
        if not source.is_file():
            raise FileNotFoundError(source)
        frame = batch.load_input(source, sheet_name)
        ids, year = batch.validate_input(frame, version=version, multi_year=dataset == PILOT)
        if dataset == PILOT:
            check_pilot_pairs(root, frame)
        elif year != HISTORICAL or len(ids) != 85:
            raise ValueError(f'{version}: a campanha atual exige 85 itens do Revalida 2025.')
        revalida = frame['Revalida ID'].astype(str).tolist()
        if first_ids is None:
            first_ids, first_revalida = ids, revalida
        elif ids != first_ids or revalida != first_revalida:
            raise ValueError(f'{version}: IDs ou ordem diferentes da prova original.')
        expected_origin = 'original' if version in {'original', 'original_e', 'new_original'} else 'gpt-4.1'
        if set(frame['model']) != {expected_origin}:
            raise ValueError(f'{version}: coluna model não corresponde à origem da prova.')
        suffix = batch.E_PROMPT_SUFFIX if version.endswith('_e') else AD_PROMPT_SUFFIX
        for cid, question, prompt in zip(ids, frame['question'], frame['prompt']):
            if prompt != batch.E_PROMPT_PREFIX + question + suffix:
                raise ValueError(f'{version}: prompt diverge do template no ID {cid}.')
        rows[version] = {
            'filename': filename, 'input_path': str(source), 'input_sha256': _sha(source),
            'row_count': len(ids), 'ids': ids,
            'prompt_sha256': {cid: hashlib.sha256(prompt.encode('utf-8')).hexdigest()
                              for cid, prompt in zip(ids, frame['prompt'])},
        }
        frames[version] = frame
    original = frames['original']
    if 'new_original' in frames:
        new = frames['new_original']
        expected = [batch.new_original_question(q, a) for q, a in
                    zip(original['question'], original['correct_answer'])]
        if (new['question'].tolist() != expected
                or new['correct_answer'].tolist() != original['correct_answer'].tolist()):
            raise ValueError('new_original: questão ou gabarito diverge da transformação da original.')
    for version, base in (('original_e', 'original'), ('shift1_e', 'shift1')):
        if version not in frames:
            continue
        left, right = frames[base], frames[version]
        if (right['question'].tolist() != [q + '\n' + batch.E_OPTION for q in left['question']]
                or right['correct_answer'].tolist() != left['correct_answer'].tolist()):
            raise ValueError(f'{version}: questão ou gabarito diverge da versão A–D.')
    for version in ('shift1', 'from_answers', 'half_1', 'half_2'):
        if version not in frames:
            continue
        if any(not alternatives_match(generated, source) for generated, source in
               zip(frames[version]['question'], original['question'])):
            raise ValueError(f'{version}: alternativas diferem da prova original.')
    if 'from_answers' in frames and frames['from_answers']['correct_answer'].tolist() != original['correct_answer'].tolist():
        raise ValueError('from_answers: gabarito difere da prova original.')
    for version in ('half_1', 'half_2'):
        if version in frames and frames[version]['correct_answer'].tolist() != original['correct_answer'].tolist():
            raise ValueError(f'{version}: gabarito difere da prova original.')
    rotation = {'A': 'B', 'B': 'C', 'C': 'D', 'D': 'A'}
    if 'shift1' in frames and frames['shift1']['correct_answer'].tolist() != [rotation[a] for a in original['correct_answer']]:
        raise ValueError('shift1: gabarito não segue o deslocamento cíclico.')
    return {version: rows[version] for version, _ in selected}


def _checked(path: str | Path) -> tuple[Path, dict[str, Any]]:
    path = Path(path).resolve()
    registry = _read(path)
    dataset = check_dataset(registry.get('dataset', HISTORICAL))
    selected = _selected(tuple(registry.get('versions', {})), dataset)
    if registry.get('schema_version') != 1:
        raise ValueError('Registro de campanha incompatível.')
    root = Path(registry['project_root']).resolve()
    if path != campaign_path(root, model=registry['model'], provider=registry['provider'],
                             replicate_id=registry['replicate_id'],
                             versions=tuple(v for v, _ in selected), dataset=dataset):
        raise ValueError('Registro de campanha fora da pasta do modelo ou com identificação divergente.')
    if registry['sheet_name'] != 'Questions':
        raise ValueError('A campanha atual exige a aba Questions.')
    ids_ref = None
    batch_ids: set[str] = set()
    for version, filename in selected:
        entry = registry['versions'][version]
        source = batch.teacher_question_path(root, filename, dataset=dataset)
        old_source = Path(entry['input_path'])
        current_sha = _sha(source) if source.is_file() else ''
        same_source = (entry['filename'] == filename and old_source == source
                       and current_sha == entry['input_sha256'])
        migrated_source = (migrated_path(root, old_source) == source
                           and migrated_equivalent(root, old_source,
                                                   entry['input_sha256'], source, current_sha)
                           and old_source.name == entry['filename'])
        if not source.is_file() or not (same_source or migrated_source):
            raise RuntimeError(f'{version}: arquivo de entrada ou hash diverge do registro.')
        frame = batch.load_input(source, registry['sheet_name'])
        ids, year = batch.validate_input(frame, version=version, multi_year=dataset == PILOT)
        if dataset == PILOT:
            check_pilot_pairs(root, frame)
        if (dataset == HISTORICAL and year != HISTORICAL) or len(ids) != entry['row_count'] or (ids_ref is not None and ids != ids_ref):
            raise RuntimeError(f'{version}: IDs ou contagem divergentes.')
        ids_ref = ids
        expected_output = batch._result_path(root, dataset, registry['model'], version,
                                             registry['replicate_id'])
        if migrated_path(root, entry['output_path']) != expected_output:
            raise RuntimeError(f'{version}: destino de resultado divergente.')
        for number, run in enumerate(entry['runs']):
            run_dir = Path(run['run_dir']).resolve()
            if not run_dir.is_relative_to(root / 'data/batches/answers'):
                raise RuntimeError(f'{version}: pasta de batch fora do projeto.')
            manifest = _read(run_dir / 'manifest.json')
            if (manifest['version'] != version or manifest['model'] != registry['model']
                    or manifest.get('provider', 'openai') != registry['provider']
                    or manifest.get('replicate_id') != registry['replicate_id']
                    or Path(manifest['input_path']) != old_source
                    or manifest['input_sha256'] != entry['input_sha256']
                    or batch._manifest_result_path(manifest) != expected_output
                    or manifest['sheet_name'] != registry['sheet_name']
                    or (number == 0 and manifest['selected_ids'] != entry.get('request_ids', ids))
                    or (number > 0 and manifest['retry_of'] != entry['runs'][number - 1]['run_dir'])):
                raise RuntimeError(f'{version}: manifesto não corresponde à campanha.')
            jsonl = run_dir / 'requests.jsonl'
            if _sha(jsonl) != manifest['jsonl_sha256']:
                raise RuntimeError(f'{version}: JSONL alterado.')
            batch._validate_jsonl(jsonl, manifest)
            if run.get('batch_id') and manifest.get('batch_id') and run['batch_id'] != manifest['batch_id']:
                raise RuntimeError(f'{version}: batch ID difere do manifesto.')
            if manifest.get('batch_id'):
                if manifest['batch_id'] in batch_ids:
                    raise RuntimeError('Mesmo batch ID associado a mais de uma versão.')
                batch_ids.add(manifest['batch_id'])
    return path, registry


def _sync(registry: dict[str, Any], version: str, number: int) -> bool:
    run = registry['versions'][version]['runs'][number]
    manifest = _read(Path(run['run_dir']) / 'manifest.json')
    updates = {
        'batch_id': manifest.get('batch_id'), 'status': manifest['status'],
        'raw_status': manifest.get('raw_status'),
        'request_count': manifest['request_count'],
        'request_counts': manifest.get('request_counts'),
        'input_file_id': manifest.get('input_file_id'),
        'output_file_id': manifest.get('output_file_id'),
        'error_file_id': manifest.get('error_file_id'),
        'submitted_at': manifest.get('submitted_at'),
        'checked_at': manifest.get('checked_at'),
        'merged_at': manifest.get('merged_at'),
        'accepted_count': manifest.get('accepted_count'),
        'failed_count': manifest.get('failed_count'),
        'effective_models': manifest.get('effective_models', []),
    }
    changed = any(run.get(key) != value for key, value in updates.items())
    run.update(updates)
    return changed


def prepare_campaign(root: str | Path, *, model: str, provider: str = 'openai',
                     replicate_id: str | None = None, sheet_name: str = 'Questions',
                     versions: tuple[str, ...] | None = None, dataset: str | None = None,
                     incremental: bool = False) -> Path:
    root = Path(root).resolve()
    dataset = current_dataset(root, dataset)
    selected = _selected(versions, dataset)
    path = campaign_path(root, model=model, provider=provider, replicate_id=replicate_id,
                         versions=tuple(v for v, _ in selected), dataset=dataset)
    claim_model_folder(path.parent, f'{provider}/{model}')
    previous_archive = None
    if incremental and dataset == PILOT:
        entries = validate_teacher_campaign(root, sheet_name=sheet_name,
                                            versions=tuple(v for v, _ in selected), dataset=dataset)
        if path.exists():
            previous = _read(path)
            if any(previous['versions'][v]['input_sha256'] != entry['input_sha256']
                   for v, entry in entries.items()):
                if any(not batch._manifest(Path(run['run_dir'])).get('merged_at')
                       for entry in previous['versions'].values() for run in entry['runs']):
                    raise RuntimeError('Consolide os lotes da edição anterior antes de ampliar a campanha.')
                previous_archive = answer_reuse.snapshot(root, path)
    if path.exists() and previous_archive is None:
        _, registry = _checked(path)
        if (registry['model'] != model or registry['provider'] != provider
                or registry['replicate_id'] != replicate_id or registry['sheet_name'] != sheet_name):
            raise ValueError('Configuração diferente da campanha já registrada.')
    else:
        if sheet_name != 'Questions':
            raise ValueError('A campanha atual exige a aba Questions.')
        if incremental and dataset == PILOT:
            for other in path.parent.glob('batches*.json'):
                if other == path:
                    continue
                for version, saved in _read(other)['versions'].items():
                    if version in entries and any(not batch._manifest(Path(run['run_dir'])).get('merged_at')
                                                  for run in saved['runs']):
                        raise RuntimeError(f'Consolide a outra campanha de {version} antes de reutilizá-la.')
            for version, entry in entries.items():
                source = batch.load_input(entry['input_path'], sheet_name)
                destination = batch._result_path(root, dataset, model, version, replicate_id)
                answers, provenance = answer_reuse.collect(
                    root, destination, source, version, f'{provider}/{model}', history=replicate_id is None)
                entry.update(output_path=str(destination), runs=[], reuse=provenance,
                             request_ids=[cid for cid in entry['ids'] if cid not in answers])
                entry['previous_result'] = answer_reuse.snapshot(root, destination)
                answer_reuse.write_result(destination, answer_reuse.output_frame(source, version, answers))
        else:
            entries = _preflight(root, model, provider, replicate_id, sheet_name, selected, dataset)
        registry = {
            'schema_version': 1, 'created_at': _now(), 'project_root': str(root),
            'year': HISTORICAL if dataset == HISTORICAL else None, 'dataset': dataset, 'provider': provider, 'model': model,
            'replicate_id': replicate_id, 'sheet_name': sheet_name,
            'versions': entries,
        }
        if previous_archive:
            registry['previous_registry'] = previous_archive
        _write(path, registry)
    for version, _ in selected:
        entry = registry['versions'][version]
        if entry['runs'] or entry.get('request_ids') == []:
            continue
        run_dir = batch.prepare_run(entry['input_path'], project_root=root, model=model,
                                    provider=provider, version=version, sheet_name=sheet_name,
                                    replicate_id=replicate_id, selected_ids=entry.get('request_ids'),
                                    incremental='request_ids' in entry)
        entry['runs'].append({'run_dir': str(run_dir)})
        _sync(registry, version, 0)
        _write(path, registry)
    _checked(path)
    return path


def submit_campaign(path: str | Path) -> dict[str, Any]:
    path, registry = _checked(path)
    if any(not entry['runs'] and entry.get('request_ids') != [] for entry in registry['versions'].values()):
        raise RuntimeError('Prepare todas as versões selecionadas antes de enviar.')
    for version in registry['versions']:
        entry = registry['versions'][version]
        if not entry['runs']:
            continue
        number = len(entry['runs']) - 1
        run_dir = Path(entry['runs'][number]['run_dir'])
        try:
            batch.submit_run(run_dir)
            entry['runs'][number].pop('last_error', None)
        except Exception as exc:
            entry['runs'][number]['last_error'] = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            _sync(registry, version, number)
            _write(path, registry)
    _checked(path)
    return registry


def refresh_campaign(path: str | Path) -> dict[str, Any]:
    path, registry = _checked(path)
    for version in registry['versions']:
        entry = registry['versions'][version]
        for number, run in enumerate(entry['runs']):
            if _sync(registry, version, number):
                _write(path, registry)
            if number < len(entry['runs']) - 1 and run.get('status') in batch.TERMINAL:
                continue
            if not run.get('batch_id'):
                continue
            try:
                info = batch.status_run(run['run_dir'])
                errors_changed = run.get('remote_errors') != info['errors']
                run['remote_errors'] = info['errors']
                cleared_error = run.pop('last_check_error', None) is not None
            except Exception as exc:
                run['last_check_error'] = f'{type(exc).__name__}: {exc}'
                _write(path, registry)
                raise
            if _sync(registry, version, number) or cleared_error or errors_changed:
                _write(path, registry)
    _checked(path)
    return registry


def all_terminal(registry: dict[str, Any]) -> bool:
    return all(entry.get('request_ids') == [] or (entry['runs'] and entry['runs'][-1].get('batch_id')
                and entry['runs'][-1].get('status') in batch.TERMINAL)
               for entry in registry['versions'].values())


def consolidate_campaign(path: str | Path) -> dict[str, Any]:
    path, registry = _checked(path)
    if not all_terminal(registry):
        raise RuntimeError('Aguarde todos os batches alcançarem um estado terminal.')
    for version in registry['versions']:
        entry = registry['versions'][version]
        if not entry['runs']:
            continue
        number = len(entry['runs']) - 1
        run_dir = Path(entry['runs'][number]['run_dir'])
        try:
            batch.download_run(run_dir)
            report = batch.merge_run(run_dir)
            entry['runs'][number].pop('last_merge_error', None)
        except Exception as exc:
            entry['runs'][number]['last_merge_error'] = f'{type(exc).__name__}: {exc}'
            _write(path, registry)
            raise
        if Path(report['output_path']) != migrated_path(Path(registry['project_root']), entry['output_path']):
            raise RuntimeError(f'{version}: resultado gravado em destino inesperado.')
        _sync(registry, version, number)
        _write(path, registry)
    return registry


def prepare_campaign_retries(path: str | Path) -> dict[str, Any]:
    path, registry = _checked(path)
    for version in registry['versions']:
        runs = registry['versions'][version]['runs']
        if not runs and registry['versions'][version].get('request_ids') == []:
            continue
        if not runs:
            raise RuntimeError(f'{version}: nenhuma execução preparada.')
        last = runs[-1]
        prepared_retry = (len(runs) > 1 and last.get('status') == 'prepared'
                          and runs[-2].get('merged_at'))
        if not prepared_retry and (not last.get('batch_id') or last.get('status') not in batch.TERMINAL):
            raise RuntimeError('Aguarde os batches terminarem antes de preparar reenvios.')
    for version in registry['versions']:
        entry = registry['versions'][version]
        if not entry['runs']:
            continue
        last = entry['runs'][-1]
        if not last.get('merged_at'):
            if (len(entry['runs']) > 1 and last.get('status') == 'prepared'
                    and entry['runs'][-2].get('merged_at')):
                continue
            raise RuntimeError(f'{version}: consolide a tentativa anterior antes de reenviar.')
        report = _read(Path(last['run_dir']) / 'review.json')
        if not report['failed']:
            continue
        run_dir = batch.prepare_retry(last['run_dir'], project_root=registry['project_root'])
        entry['runs'].append({'run_dir': str(run_dir)})
        _sync(registry, version, len(entry['runs']) - 1)
        _write(path, registry)
    return registry
