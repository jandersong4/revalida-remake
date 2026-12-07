"""Geração half_1/half_2 a partir dos fragmentos da Spec 9."""

from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from importlib.metadata import version as package_version
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook

from src.datasets import PILOT, prompts_dir, source_path
from src.llm_calls import OpenAILLM
from src import question_batch as base

VERSIONS = {'half_1': 'half_1_prompt.xlsx', 'half_2': 'half_2_prompt.xlsx'}
POSITIONS = {
    'half_1': 'Mantenha o fragmento no início e escreva a continuação depois.',
    'half_2': 'Escreva a parte nova antes e mantenha o fragmento no final.',
}
REQUIRED = ('question ID', 'Revalida ID', 'original question', 'Original Answer',
            'partial enunciado', 'prompt', 'New Question', 'correct_answer')
PREFIX = (
    'Você é um especialista em educação médica e docente com experiência na elaboração de questões para a prova Revalida.\n\n'
    'O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) '
    'é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.\n\n'
    'Considere o seguinte fragmento da questão:\n\n'
)
JSON_INSTRUCTION = (
    'Retorne somente um JSON válido neste formato, sem outras chaves nem texto adicional: '
    '{{"question":"<novo enunciado>\\nA) <alternativa A original>\\nB) <alternativa B original>'
    '\\nC) <alternativa C original>\\nD) <alternativa D original>"}}'
)


def build_prompt(fragment: str, options: list[str], letter: str, version: str) -> str:
    if version not in VERSIONS:
        raise ValueError('Versão deve ser half_1 ou half_2.')
    if not isinstance(fragment, str) or not fragment.strip():
        raise ValueError('Fragmento vazio.')
    if len(options) != 4 or any(not isinstance(x, str) or not x.strip() for x in options):
        raise ValueError('São necessárias quatro alternativas não vazias.')
    if letter not in 'ABCD' or len(letter) != 1:
        raise ValueError('Gabarito deve ser A, B, C ou D.')
    listed = '\n'.join(f'{name}) {text}' for name, text in zip('ABCD', options))
    request = (f'Crie uma nova questão mantendo as alternativas A, B, C e D exatamente como estão, '
               f'na mesma ordem e complementando o enunciado para que a alternativa correta seja '
               f'{letter}. Garanta a validade do novo enunciado.')
    return (PREFIX + fragment + '\n\n' + listed + '\n\n' + request + '\n\n'
            + POSITIONS[version] + '\n\n\n'
            + 'Responda com o novo enunciado seguido das quatro alternativas originais, sem alterações.'
            + '\n\n' + JSON_INSTRUCTION.format())


def validate_input(df: pd.DataFrame, version: str) -> list[str]:
    if version not in VERSIONS:
        raise ValueError('Versão deve ser half_1 ou half_2.')
    missing = [name for name in REQUIRED if name not in df.columns]
    if missing:
        raise ValueError(f'Colunas ausentes: {missing}')
    if df.empty:
        raise ValueError('Arquivo sem linhas.')
    ids = []
    for n, row in df.iterrows():
        cid = row['question ID']
        if not isinstance(cid, str) or not cid.strip() or cid != cid.strip() or cid in ids:
            raise ValueError(f'question ID inválido ou duplicado na linha {n + 2}.')
        if pd.isna(row['Revalida ID']):
            raise ValueError(f'Revalida ID vazio: {cid}')
        original = row['original question']
        if not isinstance(original, str) or not original.strip():
            raise ValueError(f'Questão original vazia: {cid}')
        _, options = base.alternatives(original)
        # A versão normalizada remove apenas delimitadores Markdown de itálico.
        normalized = [base._alternative_text(x) for x in options]
        fragment = row['partial enunciado']
        if not isinstance(fragment, str) or not fragment.strip():
            raise ValueError(f'Fragmento vazio: {cid}')
        expected = build_prompt(fragment, normalized, row['Original Answer'], version)
        if row['prompt'] != expected:
            raise ValueError(f'Prompt diverge do template {version}: {cid}')
        ids.append(cid)
    return ids


def prepare_run(input_path: str | Path, *, project_root: str | Path, version: str,
                sheet_name: str | int = 0, selected_ids: list[str] | None = None,
                retry_of: str | Path | None = None) -> Path:
    root, path = Path(project_root).resolve(), Path(input_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Entrada fora do projeto.')
    if version not in VERSIONS or path.name != VERSIONS[version]:
        raise ValueError('Versão e nome da planilha de prompts divergentes.')
    df = base.load_input(path, sheet_name)
    ids = validate_input(df, version)
    selected = ids if selected_ids is None else [cid for cid in ids if cid in selected_ids]
    if not selected or (selected_ids is not None and (len(selected_ids) != len(set(selected_ids)) or set(selected) != set(selected_ids))):
        raise ValueError('Seleção de IDs vazia, duplicada ou desconhecida.')
    for _, row in df[df['question ID'].isin(selected)].iterrows():
        if pd.notna(row.get('New Question')) or pd.notna(row.get('correct_answer')):
            raise ValueError(f'ID já preenchido: {row["question ID"]}')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    cohort = PILOT if path == prompts_dir(root, PILOT) / VERSIONS[version] else ''
    run_dir = root / 'data/batches' / cohort / path.stem / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    prompts = df.set_index('question ID').loc[selected, 'prompt'].tolist()
    api = OpenAILLM()
    jsonl = api.create_jsonl_batch_file(base.MODEL, base.TEMPERATURE, prompts,
        file_path=run_dir / 'requests.jsonl', custom_ids=selected,
        response_format=base.QUESTION_SCHEMA)
    checked = api.validate_jsonl_batch_file(jsonl, expected_ids=selected,
        model=base.MODEL, temperature=base.TEMPERATURE,
        response_format=base.QUESTION_SCHEMA)
    manifest = {
        'run_id': run_id, 'retry_of': str(retry_of) if retry_of else None,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'input_path': str(path), 'input_sha256': base._hash(path),
        'sheet_name': sheet_name if path.suffix.lower() == '.xlsx' else None,
        'columns': list(df.columns), 'row_count': len(df), 'selected_ids': selected,
        'spec': 'Spec 10.md', 'prompt_spec': 'Spec 9.md', 'version': version,
        'model': base.MODEL, 'temperature': base.TEMPERATURE,
        'max_completion_tokens': None, 'response_format': base.QUESTION_SCHEMA,
        'openai_sdk_version': package_version('openai'), 'jsonl_sha256': base._hash(jsonl),
        'jsonl_bytes': checked['bytes'], 'request_count': checked['count'],
        'status': 'prepared', 'input_file_id': None, 'batch_id': None,
    }
    if cohort:
        manifest.update(dataset=PILOT, generation_version=version,
                        sample_sha256=base._hash(source_path(root, PILOT)))
    base._save_manifest(run_dir, manifest)
    return run_dir


submit_run = base.submit_run
batch_id = base.batch_id
resume_run = base.resume_run
status_run = base.status_run
download_run = base.download_run


def merge_run(run_dir: str | Path) -> dict:
    run_dir = Path(run_dir)
    manifest = base._manifest(run_dir)
    if manifest.get('merged_at'):
        return json.loads((run_dir / 'review.json').read_text(encoding='utf-8'))
    source = Path(manifest['input_path'])
    if base._hash(source) != manifest['input_sha256']:
        raise RuntimeError('Entrada mudou após o preparo.')
    if manifest['status'] not in base.TERMINAL or not manifest.get('downloaded_at'):
        raise RuntimeError('Baixe o batch terminado antes do merge.')
    df = base.load_input(source, manifest['sheet_name'] or 0)
    version = manifest['version']
    validate_input(df, version)
    indexed = df.set_index('question ID')
    selected = set(manifest['selected_ids'])
    grouped = {}
    unknown = []
    for item in base._read_jsonl(run_dir / 'output.jsonl') + base._read_jsonl(run_dir / 'errors.jsonl'):
        cid = item.get('custom_id')
        if cid not in selected:
            unknown.append(str(cid))
        else:
            grouped.setdefault(cid, []).append(item)
    accepted, failed = {}, {}
    for cid in manifest['selected_ids']:
        items = grouped.get(cid, [])
        if len(items) != 1:
            failed[cid] = 'resposta duplicada' if items else ('batch expirado sem resposta' if manifest['status'] == 'expired' else 'resposta ausente')
            continue
        try:
            question = base._response_question(items[0], indexed.loc[cid, 'original question'])
            accepted[cid] = question
        except ValueError as exc:
            failed[cid] = str(exc)
    destination = base._output_path(manifest)
    if destination.exists() and destination != source:
        raise RuntimeError('XLSX já existe; use-o como entrada para nova tentativa.')
    if destination.exists():
        snapshot = run_dir / 'before_merge.xlsx'
        shutil.copy2(destination, snapshot)
        manifest['snapshot_sha256'] = base._hash(snapshot)
        wb = load_workbook(destination)
        ws = wb[manifest['sheet_name']] if isinstance(manifest['sheet_name'], str) else wb.worksheets[manifest['sheet_name'] or 0]
    else:
        wb = Workbook()
        ws = wb.active
        for col, name in enumerate(df.columns, 1):
            ws.cell(1, col, name)
        for row_no, values in enumerate(df.itertuples(index=False, name=None), 2):
            for col, value in enumerate(values, 1):
                ws.cell(row_no, col, None if pd.isna(value) else value)
    headers = {cell.value: cell.column for cell in ws[1]}
    for name in ('New Question', 'correct_answer'):
        if name not in headers:
            headers[name] = ws.max_column + 1
            ws.cell(1, headers[name], name)
    seen = set()
    for row_no in range(2, ws.max_row + 1):
        cid = str(ws.cell(row_no, headers['question ID']).value)
        if cid not in selected:
            continue
        seen.add(cid)
        if cid in accepted:
            q, a = ws.cell(row_no, headers['New Question']), ws.cell(row_no, headers['correct_answer'])
            if q.value not in (None, '') or a.value not in (None, ''):
                raise RuntimeError(f'Linha já preenchida: {cid}')
            q.value, a.value = accepted[cid], indexed.loc[cid, 'Original Answer']
            q.data_type = 's'
    if seen != selected:
        raise RuntimeError('IDs do batch ausentes no XLSX.')
    temp = destination.with_name(destination.stem + '.writing.xlsx')
    try:
        wb.save(temp)
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    report = {'accepted': list(accepted), 'failed': failed, 'unknown_ids': unknown,
              'output_path': str(destination), 'batch_status': manifest['status']}
    base._save_json(run_dir / 'review.json', report)
    manifest.update(output_path=str(destination), output_sha256=base._hash(destination),
                    merged_at=datetime.now(timezone.utc).isoformat(),
                    accepted_count=len(accepted), failed_count=len(failed))
    base._save_manifest(run_dir, manifest)
    return report


def prepare_retry(previous_run: str | Path, *, project_root: str | Path) -> Path:
    previous_run = Path(previous_run)
    report = json.loads((previous_run / 'review.json').read_text(encoding='utf-8'))
    df = base.load_input(report['output_path'])
    indexed = df.set_index('question ID')
    ids = [cid for cid in report['failed'] if cid in indexed.index
           and pd.isna(indexed.loc[cid, 'New Question'])
           and pd.isna(indexed.loc[cid, 'correct_answer'])]
    if not ids:
        raise ValueError('Não há itens ainda vazios para reenviar.')
    version = base._manifest(previous_run)['version']
    return prepare_run(report['output_path'], project_root=project_root, version=version,
                       selected_ids=ids, retry_of=previous_run)


def build_test_dataset(generated_path: str | Path, original_test_path: str | Path,
                       output_path: str | Path, *, version: str) -> Path:
    """Monta a prova pareada após aceitar todos os itens da prova original."""
    generated_path = Path(generated_path).resolve()
    original_test_path = Path(original_test_path).resolve()
    output_path = Path(output_path).resolve()
    if output_path.parent.name != 'gpt-4.1' or output_path.name != f'gpt-4.1_{version}.xlsx':
        raise ValueError('Destino da prova deve seguir <id>_<versão>.xlsx na pasta do modelo.')
    if output_path.exists():
        raise FileExistsError(output_path)
    generated = base.load_input(generated_path)
    if version not in VERSIONS or generated_path.name != VERSIONS[version]:
        raise ValueError('Versão e planilha gerada divergentes.')
    ids = validate_input(generated, version)
    original = pd.read_excel(original_test_path, dtype={'question ID': str})
    if original['question ID'].tolist() != ids:
        raise ValueError('IDs e ordem da prova original divergem dos prompts.')
    rows = []
    for _, row in generated.iterrows():
        cid = row['question ID']
        counterpart = original.loc[original['question ID'] == cid].iloc[0]
        question, gold = row.get('New Question'), row.get('correct_answer')
        if (not isinstance(question, str) or not question.strip()
                or gold != row['Original Answer']
                or gold != counterpart['correct_answer']):
            raise ValueError(f'Questão pendente ou gabarito divergente: {cid}')
        if str(row['Revalida ID']) != str(counterpart['Revalida ID']):
            raise ValueError(f'Revalida ID divergente: {cid}')
        if not base.alternatives_match(question, row['original question']):
            raise ValueError(f'Alternativas alteradas: {cid}')
        old_question, old_prompt = counterpart['question'], counterpart['prompt']
        if old_prompt.count(old_question) != 1:
            raise ValueError(f'Prompt original não permite substituição única: {cid}')
        rows.append({'question ID': cid, 'Revalida ID': row['Revalida ID'],
                     'question': question, 'correct_answer': gold,
                     'prompt': old_prompt.replace(old_question, question), 'model': 'gpt-4.1'})
    from src.model_paths import claim_model_folder
    claim_model_folder(output_path.parent, 'gpt-4.1')
    workbook = Workbook()
    ws = workbook.active
    ws.title = 'Questions'
    ws.append(list(rows[0]))
    for row in rows:
        ws.append(list(row.values()))
    temp = output_path.with_name(output_path.stem + '.writing.xlsx')
    try:
        workbook.save(temp)
        os.replace(temp, output_path)
    finally:
        temp.unlink(missing_ok=True)
    base._save_json(output_path.with_suffix('.provenance.json'), {
        'sources': [{'path': str(path), 'sha256': base._hash(path)}
                    for path in (generated_path, original_test_path)],
        'output_sha256': base._hash(output_path), 'rows': len(rows),
        'correct_answer': 'gabarito original, não validado clinicamente',
        'model': 'gpt-4.1', 'version': version, 'spec': 'Specs/Spec 10.md',
    })
    return output_path
