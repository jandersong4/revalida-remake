"""Respostas locais de provas via vLLM, com retomada por question ID (Spec 7)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Callable

import pandas as pd
from openpyxl import Workbook, load_workbook

from src.answer_batch import KNOWN_INPUTS, existing_results, load_input, resolve_input_path, validate_input
from src.datasets import PILOT, check_pilot_pairs, dataset_for_proof
from src.model_paths import claim_model_folder, migrated_path, model_name

MODEL_ID_DEFAULT = 'Qwen/Qwen2.5-7B-Instruct'
REQUIRED_OUTPUT = ('answer', 'justification')
MAX_ZERO_ATTEMPTS = 3
MAX_ATTEMPTS = 4


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f'.{uuid.uuid4().hex[:8]}.writing')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _fingerprint(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def model_slug(model_id: str) -> str:
    return model_name(model_id)


def model_folder(model_id: str) -> str:
    return model_name(model_id)


def output_schema(version: str) -> dict[str, Any]:
    if version not in {'original', 'original_e', 'new_original', 'shift1', 'shift1_e', 'from_answers'}:
        raise ValueError(f'Versão inválida: {version}')
    letters = list('ABCDE' if version.endswith('_e') else 'ABCD')
    return {'type': 'object', 'properties': {
        'answer': {'type': 'string', 'enum': letters},
        'justification': {'type': 'string'},
    }, 'required': ['answer', 'justification'], 'additionalProperties': False}


def parse_answer(text: Any, *, version: str, finish_reason: str | None) -> tuple[str, str]:
    if finish_reason != 'stop':
        raise ValueError('saída interrompida' if finish_reason == 'length' else f'finish_reason inválido: {finish_reason}')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('resposta vazia')
    cleaned = text.strip()
    fence = re.fullmatch(r'```(?:json)?\s*\n?([\s\S]*?)\n?```', cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        whole = json.loads(cleaned)
    except json.JSONDecodeError:
        whole = None
    if whole is not None and not isinstance(whole, dict):
        raise ValueError('resposta JSON não é objeto')
    decoder = json.JSONDecoder()
    objects = []
    for match in re.finditer(r'\{', cleaned):
        try:
            value, end = decoder.raw_decode(cleaned, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            objects.append((value, match.start(), end))
    if len(objects) != 1:
        raise ValueError('JSON ausente ou ambíguo')
    payload = objects[0][0]
    if set(payload) != set(REQUIRED_OUTPUT):
        raise ValueError('chaves JSON inválidas')
    if not isinstance(payload['answer'], str) or payload['answer'] not in output_schema(version)['properties']['answer']['enum']:
        raise ValueError('alternativa fora das permitidas')
    if not isinstance(payload['justification'], str) or not payload['justification'].strip():
        raise ValueError('justification vazia')
    return payload['answer'], payload['justification']


def preflight_project(root: str | Path, input_path: str | Path) -> Path:
    root = Path(root).expanduser().resolve()
    source = Path(input_path).expanduser().resolve()
    if not (root / 'src/local_answer.py').is_file() or not source.is_file() or not source.is_relative_to(root):
        raise RuntimeError('O kernel não enxerga o repositório e o XLSX local. Configure PROJECT_ROOT/INPUT_XLSX antes de carregar o modelo.')
    folder = root / 'data/batches/answers-local'
    folder.mkdir(parents=True, exist_ok=True)
    probe = folder / f'.write-probe-{uuid.uuid4().hex}'
    try:
        probe.write_text('ok', encoding='utf-8')
        if probe.read_text(encoding='utf-8') != 'ok':
            raise RuntimeError('O kernel não consegue ler o arquivo de teste no repositório.')
    finally:
        probe.unlink(missing_ok=True)
    return root


def resolve_revision(model_id: str, token: str | None = None) -> str:
    from huggingface_hub import HfApi
    return HfApi(token=token).model_info(model_id).sha


def token_lengths(df: pd.DataFrame, model_id: str, revision: str, token: str | None = None) -> dict[str, int]:
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, token=token, trust_remote_code=False)
    return {cid: len(tokenizer.apply_chat_template(
        [{'role': 'user', 'content': prompt}], tokenize=True, add_generation_prompt=True))
        for cid, prompt in zip(df['question ID'], df['prompt'])}


def prepare_run(input_path: str | Path, *, project_root: str | Path, model_id: str,
                revision: str, version: str, sheet_name: str = 'Questions',
                max_model_len: int = 2048, max_tokens: int = 256,
                retry_max_tokens: int = 512, chunk_size: int = 4,
                gpu_memory_utilization: float = 0.90, max_num_seqs: int = 1,
                enforce_eager: bool = True, seed: int = 0,
                replicate_id: str | None = None,
                lengths: dict[str, int] | None = None,
                runtime: dict[str, Any] | None = None) -> Path:
    root = preflight_project(project_root, input_path)
    source = Path(input_path).resolve()
    if source.suffix.lower() != '.xlsx':
        raise ValueError('A entrada deve ser XLSX.')
    if source.name in KNOWN_INPUTS and KNOWN_INPUTS[source.name] != version:
        raise ValueError(f'{source.name} exige VERSION={KNOWN_INPUTS[source.name]}.')
    if not revision or not isinstance(revision, str):
        raise ValueError('Informe a revisão exata do checkpoint.')
    if not model_id or '/' not in model_id:
        raise ValueError('Informe o MODEL_ID completo do Hugging Face.')
    if (not isinstance(max_model_len, int) or max_model_len <= 0 or
            not isinstance(max_tokens, int) or max_tokens <= 0 or
            not isinstance(retry_max_tokens, int) or retry_max_tokens < max_tokens or
            not isinstance(chunk_size, int) or chunk_size <= 0 or
            not isinstance(max_num_seqs, int) or max_num_seqs <= 0 or
            not 0 < gpu_memory_utilization <= 1):
        raise ValueError('Parâmetros de inferência inválidos.')
    if not enforce_eager:
        raise ValueError('O primeiro perfil T4 exige enforce_eager=True.')
    if replicate_id is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', replicate_id):
        raise ValueError('REPLICATE_ID inválido.')
    df = load_input(source, sheet_name)
    dataset = dataset_for_proof(root, source)
    ids, year = validate_input(df, version=version, multi_year=dataset == PILOT)
    if dataset == PILOT:
        check_pilot_pairs(root, df)
    if lengths is None or set(lengths) != set(ids):
        raise ValueError('Meça os tokens de todos os prompts com o chat template antes do preparo.')
    oversized = [cid for cid in ids if lengths[cid] + retry_max_tokens > max_model_len]
    if oversized:
        raise ValueError(f'Prompts excedem max_model_len após reserva de {retry_max_tokens} tokens: {oversized}')
    config = {'model_id': model_id, 'revision': revision, 'version': version,
              'input_sha256': _sha(source), 'sheet_name': sheet_name,
              'dtype': 'float16', 'quantization': None, 'tensor_parallel_size': 1,
              'max_model_len': max_model_len, 'max_tokens': max_tokens,
              'retry_max_tokens': retry_max_tokens, 'chunk_size': chunk_size,
              'gpu_memory_utilization': gpu_memory_utilization,
              'max_num_seqs': max_num_seqs, 'enforce_eager': enforce_eager,
              'cpu_offload_gb': 0, 'seed': seed, 'structured_outputs': 'json/auto',
              'runtime': runtime or {},
              'attempts_temperature_0': MAX_ZERO_ATTEMPTS,
              'attempts_temperature_0_1': 1,
              'prompt_lengths_sha256': _fingerprint(lengths)}
    slug = model_slug(model_id)
    suffix = f'__{replicate_id}' if replicate_id else ''
    result = root / 'data/results' / (dataset or year) / model_folder(model_id) / f'{slug}_{version}{suffix}.xlsx'
    if dataset == PILOT and not result.exists() and existing_results(result.parent, model_id, version):
        raise RuntimeError(f'Resultado já existe para {model_id} em {version}.')
    claim_model_folder(result.parent, model_id)
    provenance = result.with_suffix('.provenance.json')
    fingerprint = _fingerprint(config)
    if result.exists():
        if not provenance.is_file():
            raise RuntimeError('Resultado sem proveniência; não é seguro retomá-lo.')
        previous = json.loads(provenance.read_text(encoding='utf-8'))
        if previous.get('config_fingerprint') != fingerprint:
            raise RuntimeError('Resultado existente usa entrada, modelo ou parâmetros diferentes. Defina REPLICATE_ID.')
        _verify_result(result, df)
    elif provenance.exists():
        raise RuntimeError('Proveniência sem XLSX consolidado.')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    run_dir = root / 'data/batches/answers-local' / (dataset or '') / source.stem / slug / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {'run_id': run_id, 'created_at': _now(), 'project_root': str(root),
                'input_path': str(source), 'result_path': str(result),
                'provenance_path': str(provenance), 'question_ids': ids,
                'revalida_id': year, 'config': config, 'config_fingerprint': fingerprint,
                'code_sha256': _sha(Path(__file__)), 'runtime': runtime or {},
                'prompt_lengths': lengths, 'next_group': 0}
    if dataset:
        manifest['dataset'] = dataset
    _write_json(run_dir / 'manifest.json', manifest)
    if not result.exists():
        _create_empty_result(result, df, version if dataset == PILOT else None)
        _write_json(provenance, {'config_fingerprint': fingerprint,
                                 'manifest_path': str(run_dir / 'manifest.json'),
                                 'created_at': _now()})
    return run_dir


def _create_empty_result(path: Path, source: pd.DataFrame, version: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Questions'
    ws.append([*source.columns, *REQUIRED_OUTPUT] + (['Version'] if version else []))
    for row in source.itertuples(index=False, name=None):
        ws.append([None if pd.isna(x) else x for x in row] + [None, None] + ([version] if version else []))
    _save_workbook(path, wb)


def _save_workbook(path: Path, wb: Any) -> None:
    temp = path.with_name(path.stem + f'.{uuid.uuid4().hex[:8]}.writing.xlsx')
    try:
        wb.save(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _verify_result(path: Path, source: pd.DataFrame) -> None:
    actual = pd.read_excel(path, sheet_name='Questions', dtype={'question ID': str})
    expected = [*source.columns, *REQUIRED_OUTPUT]
    if path.parent.parent.name == PILOT:
        expected.append('Version')
        version = path.stem.split('__', 1)[0].removeprefix(path.parent.name + '_')
        if 'Version' not in actual or not actual['Version'].eq(version).all():
            raise RuntimeError('Version do resultado diverge do nome do arquivo.')
    if list(actual.columns) != expected:
        raise RuntimeError('Colunas do resultado divergentes.')
    if actual['question ID'].tolist() != source['question ID'].tolist():
        raise RuntimeError('IDs ou ordem do resultado divergentes.')
    for name in source.columns:
        if actual[name].fillna('').astype(str).tolist() != source[name].fillna('').astype(str).tolist():
            raise RuntimeError(f'Coluna original alterada: {name}')
    if (actual['answer'].notna() != actual['justification'].notna()).any():
        raise RuntimeError('answer e justification devem estar preenchidas juntas.')
    for value in actual.loc[actual['answer'].notna(), 'justification']:
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError('justification preenchida inválida no resultado.')


def _load(run_dir: str | Path) -> tuple[Path, dict[str, Any], pd.DataFrame]:
    run_dir = Path(run_dir).resolve()
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    if _fingerprint(manifest['config']) != manifest['config_fingerprint']:
        raise RuntimeError('Configuração do manifesto alterada.')
    source = resolve_input_path(manifest['project_root'], manifest['input_path'],
                                manifest['config']['input_sha256'])
    df = load_input(source, manifest['config']['sheet_name'])
    dataset = manifest.get('dataset')
    ids, year = validate_input(df, version=manifest['config']['version'], multi_year=dataset == PILOT)
    if dataset == PILOT:
        check_pilot_pairs(manifest['project_root'], df)
    if ids != manifest['question_ids'] or year != manifest['revalida_id']:
        raise RuntimeError('IDs do manifesto divergentes.')
    result = migrated_path(Path(manifest['project_root']), manifest['result_path'])
    provenance = json.loads(migrated_path(Path(manifest['project_root']), manifest['provenance_path']).read_text(encoding='utf-8'))
    if provenance.get('config_fingerprint') != manifest['config_fingerprint']:
        raise RuntimeError('Proveniência do resultado divergente.')
    _verify_result(result, df)
    allowed = set(output_schema(manifest['config']['version'])['properties']['answer']['enum'])
    saved = pd.read_excel(result, sheet_name='Questions')
    if any(value not in allowed for value in saved['answer'].dropna()):
        raise RuntimeError('Resultado contém alternativa fora das permitidas.')
    return run_dir, manifest, df


def _saved_result(manifest: dict[str, Any]) -> Path:
    return migrated_path(Path(manifest['project_root']), manifest['result_path'])


def _raw_records(run_dir: Path) -> list[dict[str, Any]]:
    records = []
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    hashes = manifest.get('raw_sha256', {})
    for path in sorted(run_dir.glob('attempt_group_*.json')):
        if path.name in hashes and _sha(path) != hashes[path.name]:
            raise RuntimeError(f'Artefato bruto alterado: {path.name}')
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, list):
            raise RuntimeError(f'Artefato bruto inválido: {path}')
        records.extend(data)
    return records


def reconcile(run_dir: str | Path) -> dict[str, Any]:
    run_dir, manifest, df = _load(run_dir)
    records = _raw_records(run_dir)
    ids = set(manifest['question_ids'])
    prompts = df.set_index('question ID')['prompt'].to_dict()
    result = _saved_result(manifest)
    wb = load_workbook(result)
    ws = wb['Questions']
    columns = {cell.value: cell.column for cell in ws[1]}
    rows = {str(ws.cell(i, columns['question ID']).value): i for i in range(2, ws.max_row + 1)}
    attempts: dict[str, list[dict[str, Any]]] = {cid: [] for cid in ids}
    seen_attempts: set[tuple[str, int]] = set()
    accepted: dict[str, tuple[str, str]] = {}
    failures: dict[str, str] = {}
    for record in records:
        cid = record.get('question_id')
        if cid not in ids or record.get('prompt_sha256') != hashlib.sha256(prompts[cid].encode()).hexdigest():
            raise RuntimeError(f'Artefato bruto com ID/prompt divergente: {cid}')
        attempt_key = (cid, record.get('attempt'))
        if (not isinstance(attempt_key[1], int) or not 1 <= attempt_key[1] <= MAX_ATTEMPTS
                or attempt_key in seen_attempts):
            raise RuntimeError(f'Tentativa bruta inválida ou duplicada: {attempt_key}')
        seen_attempts.add(attempt_key)
        attempts[cid].append(record)
        if cid in accepted:
            continue
        try:
            if record.get('error'):
                raise ValueError(str(record['error']))
            answer = parse_answer(record.get('text'), version=manifest['config']['version'],
                                  finish_reason=record.get('finish_reason'))
            accepted[cid] = answer
            failures.pop(cid, None)
        except ValueError as exc:
            failures[cid] = str(exc)
    changed = False
    for cid, (answer, justification) in accepted.items():
        row = rows[cid]
        ac = ws.cell(row, columns['answer'])
        jc = ws.cell(row, columns['justification'])
        if ac.value is None and jc.value is None:
            ac.value, jc.value = answer, justification
            changed = True
        elif ac.value != answer or jc.value != justification:
            raise RuntimeError(f'Resposta aceita divergente no XLSX: {cid}')
    if changed:
        snapshot = run_dir / f'before_merge_{len(records):04d}.xlsx'
        if not snapshot.exists():
            import shutil
            shutil.copy2(result, snapshot)
        _save_workbook(result, wb)
    report = {'accepted': sorted(accepted), 'failures': failures,
              'attempt_counts': {cid: len(items) for cid, items in attempts.items()},
              'result_path': str(result), 'result_sha256': _sha(result)}
    _write_json(run_dir / 'review.json', report)
    return report


def pending(run_dir: str | Path) -> list[dict[str, Any]]:
    run_dir, manifest, df = _load(run_dir)
    reconcile(run_dir)
    records = _raw_records(run_dir)
    by_id: dict[str, list[dict[str, Any]]] = {cid: [] for cid in manifest['question_ids']}
    for record in records:
        by_id[record['question_id']].append(record)
    result = pd.read_excel(_saved_result(manifest), sheet_name='Questions', dtype={'question ID': str}).set_index('question ID')
    work = []
    for _, row in df.iterrows():
        cid = row['question ID']
        answer, justification = result.loc[cid, ['answer', 'justification']]
        if pd.notna(answer) and pd.notna(justification):
            continue
        count = len(by_id[cid])
        if count >= MAX_ATTEMPTS:
            continue
        last = by_id[cid][-1] if count else None
        cap = (manifest['config']['retry_max_tokens'] if last and last.get('finish_reason') == 'length'
               else (last['max_tokens'] if last else manifest['config']['max_tokens']))
        work.append({'question_id': cid, 'prompt': row['prompt'], 'attempt': count + 1,
                     'temperature': 0.0 if count < MAX_ZERO_ATTEMPTS else 0.1,
                     'max_tokens': cap})
    return work


def run_pass(run_dir: str | Path, infer: Callable[[list[str], float, int, dict[str, Any]], list[dict[str, Any]]],
             *, max_groups: int | None = None, max_attempt: int = MAX_ATTEMPTS,
             max_items_per_group: int | None = None) -> dict[str, Any]:
    run_dir, manifest, _ = _load(run_dir)
    # Um kernel pode cair depois de salvar o grupo bruto e antes de atualizar
    # o manifesto. Reconcilie esse grupo em vez de gerar os mesmos IDs de novo.
    existing_numbers = [int(p.stem.rsplit('_', 1)[1]) for p in run_dir.glob('attempt_group_*.json')]
    next_group = max(existing_numbers, default=-1) + 1
    if manifest['next_group'] != next_group:
        manifest['next_group'] = next_group
        _write_json(run_dir / 'manifest.json', manifest)
    if not 1 <= max_attempt <= MAX_ATTEMPTS:
        raise ValueError('max_attempt inválido.')
    work = [item for item in pending(run_dir) if item['attempt'] <= max_attempt]
    groups = 0
    while work:
        if max_groups is not None and groups >= max_groups:
            break
        first = work[0]
        group_size = min(manifest['config']['chunk_size'], max_items_per_group or manifest['config']['chunk_size'])
        subset = [x for x in work if (x['temperature'], x['max_tokens']) ==
                  (first['temperature'], first['max_tokens'])][:group_size]
        started = monotonic()
        outputs = infer([x['prompt'] for x in subset], first['temperature'], first['max_tokens'],
                        output_schema(manifest['config']['version']))
        elapsed = monotonic() - started
        if len(outputs) != len(subset):
            raise RuntimeError('O vLLM retornou quantidade de saídas diferente dos prompts.')
        records = []
        for item, output in zip(subset, outputs):
            records.append({'question_id': item['question_id'],
                            'prompt_sha256': hashlib.sha256(item['prompt'].encode()).hexdigest(),
                            'attempt': item['attempt'], 'temperature': item['temperature'],
                            'max_tokens': item['max_tokens'], 'elapsed_group_seconds': elapsed,
                            'text': output.get('text'), 'finish_reason': output.get('finish_reason'),
                            'error': output.get('error'), 'created_at': _now()})
        number = manifest['next_group']
        artifact = run_dir / f'attempt_group_{number:06d}.json'
        if artifact.exists():
            raise RuntimeError('Número de grupo já existe; recarregue o manifesto.')
        _write_json(artifact, records)  # Bruto salvo antes de interpretar e atualizar o XLSX.
        manifest['next_group'] = number + 1
        manifest.setdefault('raw_sha256', {})[artifact.name] = _sha(artifact)
        _write_json(run_dir / 'manifest.json', manifest)
        report = reconcile(run_dir)
        groups += 1
        work = [item for item in pending(run_dir) if item['attempt'] <= max_attempt]
    return {'groups': groups, 'pending': len(work), 'report': reconcile(run_dir)}


def status(run_dir: str | Path) -> dict[str, Any]:
    run_dir, manifest, df = _load(run_dir)
    report = reconcile(run_dir)
    output = pd.read_excel(_saved_result(manifest), sheet_name='Questions')
    waiting = pending(run_dir)
    return {'total': len(df), 'accepted': int(output['answer'].notna().sum()),
            'pending': len(waiting), 'exhausted': len(df) - int(output['answer'].notna().sum()) - len(waiting),
            'failures': report['failures'], 'result_path': str(_saved_result(manifest))}


def make_vllm_infer(manifest: dict[str, Any]) -> tuple[Any, Callable]:
    """Carrega um único engine FP16; nunca quantiza nem faz CPU offload."""
    from vllm import LLM, SamplingParams
    from vllm.sampling_params import StructuredOutputsParams
    config = manifest['config']
    llm = LLM(model=config['model_id'], revision=config['revision'], dtype='float16',
              tensor_parallel_size=1, max_model_len=config['max_model_len'],
              max_num_seqs=config['max_num_seqs'],
              gpu_memory_utilization=config['gpu_memory_utilization'],
              enforce_eager=config['enforce_eager'],
              cpu_offload_gb=0, trust_remote_code=False)

    def infer(prompts: list[str], temperature: float, max_tokens: int, schema: dict) -> list[dict]:
        params = SamplingParams(temperature=temperature, max_tokens=max_tokens,
                                seed=config['seed'],
                                structured_outputs=StructuredOutputsParams(json=schema))
        messages = [[{'role': 'user', 'content': prompt}] for prompt in prompts]
        outputs = llm.chat(messages, sampling_params=params, use_tqdm=False)
        rows = []
        for output in outputs:
            completion = output.outputs[0] if output.outputs else None
            rows.append({'text': completion.text if completion else None,
                         'finish_reason': getattr(completion, 'finish_reason', None), 'error': None})
        return rows

    return llm, infer
