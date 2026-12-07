"""Incremental generation and publication shared by pilot exam variants."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook

from src import answer_batch, question_batch as base
from src.build_enunciado_sentences import COUNT, SEGMENT_PROVENANCE, SENTENCES
from src.datasets import PILOT, check_pilot_pairs, prompts_dir, source_path, source_rows, teacher_dir
from src.model_paths import claim_model_folder, model_name

PROMPT_SHEET = 'Questions'
PROOF_COLUMNS = answer_batch.REQUIRED
RESULT_COLUMNS = ('New Question', 'correct_answer')


@dataclass(frozen=True)
class GenerationFlow:
    version: str
    filename: str
    template: str
    prompt_fields: Callable[[Path, dict, str, str], dict[str, str]]
    target: Callable[[str], str]
    validate: Callable[[pd.DataFrame], list[str]]
    prepare: Callable[..., Path]
    merge: Callable[[Path], dict]
    export_csv: bool = False
    historical_input: str | None = None
    extra_columns: tuple[str, ...] = ()
    additional_sources: tuple[str, ...] = ()
    describe_inputs: Callable[[Path, list[dict]], dict] | None = None


def _write_if_changed(path: Path, content: bytes) -> None:
    if path.is_file() and path.read_bytes() == content:
        return
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.writing')
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _export_csv(root: Path, working_path: Path, working: pd.DataFrame) -> None:
    path = working_path.with_suffix('.csv')
    content = working.to_csv(index=False, lineterminator='\n').encode('utf-8')
    _write_if_changed(path, content)
    record = {
        'source': str(working_path.relative_to(root)),
        'source_sha256': base._hash(working_path),
        'output_sha256': base._hash(path),
        'rows': len(working),
    }
    provenance = path.with_suffix('.csv.provenance.json')
    metadata = json.dumps(record, ensure_ascii=False, indent=2) + '\n'
    _write_if_changed(provenance, metadata.encode('utf-8'))


def pilot_paths(flow: GenerationFlow, root: str | Path) -> tuple[Path, Path, Path]:
    root = Path(root).resolve()
    folder = teacher_dir(root, PILOT)
    model = model_name(base.MODEL)
    return (prompts_dir(root, PILOT) / flow.filename,
            folder / 'original question.xlsx',
            folder / model / f'{model}_{flow.version}.xlsx')


@contextmanager
def _pilot_lock(flow: GenerationFlow, root: Path):
    folder = prompts_dir(root, PILOT)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f'.{flow.version}.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _pairs(frame: pd.DataFrame):
    return list(zip(frame['question ID'], frame['Revalida ID'].astype(str)))


def _checked_result(question: str, original: str) -> None:
    if not base.alternatives_match(question, original):
        raise ValueError('Alternativas A–D diferentes das alternativas da fonte.')


def _proof_question(text: str) -> str:
    return base._alternative_text(text)


def _assemble_input(flow: GenerationFlow, root: Path, original_path: Path, proof_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = source_rows(source_path(root, PILOT))
    original = answer_batch.load_input(original_path)
    answer_batch.validate_input(original, version='original', multi_year=True)
    check_pilot_pairs(root, original)
    originals = original.set_index('question ID')
    expected = {}
    for row in rows:
        cid, rid = row['question ID'], row['Revalida ID']
        if (not cid or not rid or cid in expected or cid != row['question_id'] or rid != row['revalida_id']
                or row['correct_option'] not in base.TARGET):
            raise ValueError(f'Identificadores ou gabarito inválidos no sample: {cid}.')
        key = row['correct_option']
        raw = row['enunciado'].strip() + '\n\n' + '\n'.join(f'{k}) {row[k].strip()}' for k in 'ABCD')
        anchor = originals.loc[cid]
        if (raw.replace('*', '') != anchor['question'] or key != anchor['correct_answer']
                or anchor['model'] != 'original'):
            raise ValueError(f'Prova original diverge do CSV para {cid}.')
        expected[cid] = {
            'question ID': cid, 'Revalida ID': rid, 'original question': raw, 'Original Answer': key,
            **flow.prompt_fields(root, row, raw, key),
            'New Question': None, 'correct_answer': None,
        }

    claim_model_folder(proof_path.parent, base.MODEL)
    seed = answer_batch.load_input(proof_path)
    ids, _ = answer_batch.validate_input(seed, version=flow.version, multi_year=True)
    if not set(ids) <= expected.keys() or set(seed['model']) != {base.MODEL}:
        raise ValueError(f'Os IDs ou o modelo de {flow.version} divergem do sample.')
    seed = seed.set_index('question ID', drop=False)
    for cid, prior in seed.iterrows():
        row, anchor = expected[cid], originals.loc[cid]
        if (str(prior['Revalida ID']) != row['Revalida ID'] or prior['correct_answer'] != flow.target(row['Original Answer'])
                or prior['prompt'] != anchor['prompt'].replace(anchor['question'], prior['question'], 1)):
            raise ValueError(f'Gabarito, Revalida ID ou prompt divergente na prova {flow.version}: {cid}.')
        _checked_result(prior['question'], row['original question'])
        row.update({'New Question': prior['question'], 'correct_answer': prior['correct_answer']})
    input_columns = (*base.REQUIRED[:-1], *flow.extra_columns, 'prompt')
    if flow.historical_input:
        history_path = root / flow.historical_input
        seen = set()
        if not history_path.is_file():
            history = []
        elif history_path.suffix == '.csv':
            history = source_rows(history_path)
        else:
            history = base.load_input(history_path, PROMPT_SHEET).to_dict('records')
        for prior in history:
            prior['Revalida ID'] = str(prior['Revalida ID'])
            cid = prior['question ID']
            if cid in seen or cid not in seed.index:
                raise ValueError(f'ID desconhecido ou duplicado no CSV histórico: {cid}.')
            seen.add(cid)
            row = expected[cid]
            if (any(prior[k] != row[k] for k in input_columns)
                    or prior['correct_answer'] != row['correct_answer']
                    or _proof_question(prior['New Question']) != _proof_question(row['New Question'])):
                raise ValueError(f'Planilha histórica diverge da prova existente: {cid}.')
            row['New Question'] = prior['New Question']
    prepared = pd.DataFrame(expected.values(), columns=[*input_columns, *RESULT_COLUMNS])
    flow.validate(prepared)
    return prepared, seed


def _check_working(flow: GenerationFlow, expected: pd.DataFrame, working: pd.DataFrame, seed: pd.DataFrame) -> list[str]:
    if list(working.columns) != list(expected.columns) or _pairs(working) != _pairs(expected):
        raise ValueError('Cabeçalhos, IDs ou ordem da planilha de trabalho divergem do sample.')
    pending = []
    for wanted, row in zip(expected.to_dict('records'), working.to_dict('records')):
        cid = row['question ID']
        if any(row[k] != wanted[k] for k in ('original question', 'Original Answer', 'prompt', *flow.extra_columns)):
            raise ValueError(f'Entrada de geração divergente na planilha de trabalho: {cid}.')
        question, gold = (row[k] for k in RESULT_COLUMNS)
        if pd.isna(question) and pd.isna(gold) and cid not in seed.index:
            pending.append(cid)
            continue
        if not isinstance(question, str) or not question.strip() or gold != flow.target(wanted['Original Answer']):
            raise ValueError(f'Questão ausente ou gabarito divergente na planilha de trabalho: {cid}.')
        _checked_result(question, wanted['original question'])
        if cid in seed.index and _proof_question(question) != _proof_question(wanted['New Question']):
            raise ValueError(f'Questão já publicada diverge da planilha de trabalho: {cid}.')
    return pending


def _save_table(path: Path, frame: pd.DataFrame, sheet: str, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.stem}.{uuid.uuid4().hex}.xlsx')
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(list(frame.columns))
    for row in frame.itertuples(index=False, name=None):
        ws.append([None if pd.isna(value) else value for value in row])
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
    try:
        wb.save(temp)
        with load_workbook_readonly(temp) as check:
            written = list(check[sheet].values)
        expected = [tuple(frame.columns), *[tuple(None if pd.isna(value) else value for value in row)
                                           for row in frame.itertuples(index=False, name=None)]]
        if written != expected:
            raise ValueError(f'Conteúdo do XLSX não confere após a reabertura: {path}.')
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        wb.close()
        temp.unlink(missing_ok=True)


@contextmanager
def load_workbook_readonly(path: Path):
    workbook = load_workbook(path, read_only=True)
    try:
        yield workbook
    finally:
        workbook.close()


def _pilot_state(flow: GenerationFlow, root: Path):
    path, original, proof = pilot_paths(flow, root)
    inputs = [source_path(root, PILOT), original, proof]
    if flow.historical_input and (root / flow.historical_input).is_file():
        inputs.append(root / flow.historical_input)
    inputs.extend(root / path for path in flow.additional_sources)
    hashes = {str(p.relative_to(root)): base._hash(p) for p in inputs}
    expected, seed = _assemble_input(flow, root, original, proof)
    if any(base._hash(root / p) != digest for p, digest in hashes.items()):
        raise RuntimeError('Uma entrada mudou durante a preparação.')
    if path.is_file():
        working = base.load_input(path, PROMPT_SHEET)
    else:
        working = expected
        _save_table(path, working, PROMPT_SHEET)
        base._save_json(path.with_suffix('.provenance.json'), {
            'dataset': PILOT, 'version': flow.version, 'model': base.MODEL,
            'sources_sha256': hashes, 'initial_sha256': base._hash(path),
            'reused_ids': list(seed.index), 'template': flow.template,
            **(flow.describe_inputs(root, source_rows(source_path(root, PILOT))) if flow.describe_inputs else {}),
        })
    pending = _check_working(flow, expected, working, seed)
    if flow.export_csv:
        _export_csv(root, path, working)
    return working, seed, pending


def pilot_status(flow: GenerationFlow, project_root: str | Path) -> dict:
    root = Path(project_root).resolve()
    with _pilot_lock(flow, root):
        working, seed, pending = _pilot_state(flow, root)
        return {'rows': len(working), 'already_in_proof': len(seed), 'pending_ids': pending,
                'ready': len(working) - len(pending)}


def _same_generation_source(root: Path, expected_hash: str | None) -> bool:
    current = source_path(root, PILOT)
    if expected_hash == base._hash(current):
        return True
    if not isinstance(expected_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_hash):
        return False
    snapshot = root / SEGMENT_PROVENANCE / expected_hash / 'before.csv'
    if not snapshot.with_name('manifest.json').is_file() or not snapshot.is_file():
        return False
    if base._hash(snapshot) != expected_hash:
        return False
    before, after = source_rows(snapshot), source_rows(current)
    for row in before + after:
        row.pop(SENTENCES, None)
        row.pop(COUNT, None)
    return before == after


def _check_pilot_run(flow: GenerationFlow, root: Path, run_dir: Path) -> dict:
    path, _, _ = pilot_paths(flow, root)
    folder = root / 'data/batches' / PILOT / path.stem
    if run_dir.parent != folder:
        raise ValueError(f'Selecione uma tentativa {flow.version} deste piloto.')
    manifest = base._manifest(run_dir)
    if (manifest.get('dataset') != PILOT or manifest.get('generation_version') != flow.version
            or manifest.get('input_path') != str(path)
            or not _same_generation_source(root, manifest.get('sample_sha256'))):
        raise ValueError('A tentativa pertence a outro dataset ou o CSV mudou.')
    return manifest


def prepare_pilot_run(flow: GenerationFlow, project_root: str | Path, *, resume_run_dir=None, retry_of=None) -> Path | None:
    root = Path(project_root).resolve()
    path, _, _ = pilot_paths(flow, root)
    with _pilot_lock(flow, root):
        _, _, pending = _pilot_state(flow, root)
        if resume_run_dir is not None:
            run_dir = Path(resume_run_dir).resolve()
            _check_pilot_run(flow, root, run_dir)
            return run_dir
        if not pending:
            return None
        folder = root / 'data/batches' / PILOT / path.stem
        outstanding = []
        for manifest_path in folder.glob('*/manifest.json'):
            run_dir = manifest_path.parent
            if not base._manifest(run_dir).get('merged_at'):
                _check_pilot_run(flow, root, run_dir)
                outstanding.append(run_dir)
        if len(outstanding) > 1:
            raise RuntimeError('Há mais de uma tentativa pendente. Indique RESUME_RUN_DIR.')
        if outstanding:
            if retry_of is not None:
                raise RuntimeError(f'Retome a tentativa pendente: {outstanding[0]}.')
            return outstanding[0]
        previous = Path(retry_of).resolve() if retry_of else None
        if previous:
            manifest = _check_pilot_run(flow, root, previous)
            if not manifest.get('merged_at'):
                raise ValueError('Reconcilie a tentativa anterior antes do reenvio.')
            failed = json.loads((previous / 'review.json').read_text(encoding='utf-8'))['failed']
            pending = [item for item in pending if item in failed]
            if not pending:
                return None
        return flow.prepare(path, project_root=root, sheet_name=PROMPT_SHEET,
                           selected_ids=pending, retry_of=previous)


def submit_pilot_run(flow: GenerationFlow, project_root: str | Path, run_dir: str | Path) -> str:
    root, run_dir = Path(project_root).resolve(), Path(run_dir).resolve()
    with _pilot_lock(flow, root):
        manifest = _check_pilot_run(flow, root, run_dir)
        if not manifest.get('batch_id'):
            _, _, pending = _pilot_state(flow, root)
            if not set(manifest['selected_ids']) <= set(pending):
                raise RuntimeError('O lote inclui questões que já estão preenchidas.')
        return base.submit_run(run_dir)


def merge_pilot_run(flow: GenerationFlow, project_root: str | Path, run_dir: str | Path) -> dict:
    root, run_dir = Path(project_root).resolve(), Path(run_dir).resolve()
    with _pilot_lock(flow, root):
        _check_pilot_run(flow, root, run_dir)
        review = flow.merge(run_dir)
        if flow.export_csv:
            _pilot_state(flow, root)
        return review


def build_pilot_exam(flow: GenerationFlow, project_root: str | Path) -> Path:
    root = Path(project_root).resolve()
    path, original_path, proof_path = pilot_paths(flow, root)
    with _pilot_lock(flow, root):
        working, seed, pending = _pilot_state(flow, root)
        if pending:
            raise ValueError(f'Prova incompleta: faltam {len(pending)} questões aceitas.')
        if len(seed) == len(working):
            check_pilot_pairs(root, seed)
            return proof_path
        original = answer_batch.load_input(original_path).set_index('question ID')
        rows = []
        for _, row in working.iterrows():
            cid = row['question ID']
            if cid in seed.index:
                rows.append(seed.loc[cid, list(PROOF_COLUMNS)].tolist())
                continue
            anchor = original.loc[cid]
            question = _proof_question(row['New Question'])
            prompt = anchor['prompt'].replace(anchor['question'], question, 1)
            rows.append([cid, row['Revalida ID'], question, row['correct_answer'], prompt, base.MODEL])
        # Retain the literal string IDs in the consolidated workbook.
        proof = pd.DataFrame(rows, columns=PROOF_COLUMNS)
        proof['Revalida ID'] = proof['Revalida ID'].astype(str)
        check_pilot_pairs(root, proof)
        answer_batch.validate_input(proof, version=flow.version, multi_year=True)
        old_digest = base._hash(proof_path)
        archive = root / 'data/provenance' / flow.version / PILOT / old_digest / proof_path.name
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            shutil.copy2(proof_path, archive)
        if base._hash(archive) != old_digest:
            raise RuntimeError('Cópia de referência da prova anterior diverge.')
        previous_manifest = proof_path.with_suffix('.provenance.json')
        if previous_manifest.is_file() and not archive.with_suffix('.provenance.json').exists():
            shutil.copy2(previous_manifest, archive.with_suffix('.provenance.json'))
        claim_model_folder(proof_path.parent, base.MODEL)
        sources = {str(p.relative_to(root)): base._hash(p)
                   for p in (source_path(root, PILOT), original_path, path, archive)}
        _save_table(proof_path, proof, 'Questions', replace=True)
        base._save_json(proof_path.with_suffix('.provenance.json'), {
            'dataset': PILOT, 'version': flow.version, 'model': base.MODEL,
            'sources_sha256': sources, 'previous_sha256': old_digest,
            'output_sha256': base._hash(proof_path), 'rows': len(proof),
            'reused_ids': list(seed.index), 'clinical_review': 'pending',
        })
        return proof_path
