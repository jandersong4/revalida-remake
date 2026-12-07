"""One-time, local migration of the Revalida 2025 model-named artifacts."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

from src.model_paths import MIGRATION, model_name

RESULT_NAMES = {
    'GPT 4.1': 'gpt-4.1',
    'GPT 4.1 Mini': 'gpt-4.1-mini',
    'Sabiá 4': 'sabia-4',
    'Sabiazinho 4': 'sabiazinho-4',
    'nvidia-nemotron-3.5-bolt-e4b-50853202': 'nemotron-3.5-bolt-e4b',
    'nvidia-nemotron-3.5-lightning-30b-a3b-57b7e204': 'nemotron-3.5-lightning-30b-a3b',
}
TEACHER_VERSIONS = {
    'GPT-4.1_shift_1': 'shift1',
    'GPT-4.1_shift_1_E': 'shift1_e',
    'GPT-4.1_from_answers': 'from_answers',
    'GPT-4.1_half_1': 'half_1',
    'GPT-4.1_half_2': 'half_2',
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest_path = root / MIGRATION
    if manifest_path.exists():
        raise FileExistsError(manifest_path)
    archive = root / 'data/provenance/model_id_naming_20261113/originals'
    pairs: list[tuple[Path, Path]] = []
    teacher = root / 'data/Teacher Questions/2025'
    for old_stem, version in TEACHER_VERSIONS.items():
        for suffix in ('.xlsx', '.provenance.json'):
            old = teacher / 'GPT-4.1' / (old_stem + suffix)
            if old.exists():
                pairs.append((old, teacher / 'gpt-4.1' / f'gpt-4.1_{version}{suffix}'))
    results = root / 'data/results/2025'
    for old_folder, new_folder in RESULT_NAMES.items():
        for old in (results / old_folder).iterdir():
            name = old.name
            if old.suffix == '.xlsx':
                old_prefix = old_folder if old_folder.startswith('nvidia-') else new_folder
                if not name.startswith(old_prefix + '_'):
                    raise ValueError(f'Prefixo inesperado: {old}')
                name = new_folder + name[len(old_prefix):]
            pairs.append((old, results / new_folder / name))
    if len({new for _, new in pairs}) != len(pairs):
        raise ValueError('Colisão de caminhos de destino.')
    for old, new in pairs:
        if not old.is_file() or new.exists():
            raise ValueError(f'Origem ausente ou destino ocupado: {old} => {new}')
    records = []
    for old, new in pairs:
        rel_old, rel_new = old.relative_to(root), new.relative_to(root)
        before = sha(old)
        # Keep an exact snapshot of every XLSX whose generator label changes.
        change_model = False
        if old.suffix == '.xlsx':
            workbook = load_workbook(old, read_only=True, data_only=True)
            sheet = workbook['Questions'] if 'Questions' in workbook else workbook.active
            header = next(sheet.iter_rows(values_only=True))
            model_index = header.index('model')
            model_values = {row[model_index] for row in sheet.iter_rows(min_row=2, values_only=True)}
            workbook.close()
            change_model = model_values == {'GPT-4.1'}
        archived = None
        if change_model or (old.name.endswith('.provenance.json') and old.parent.name == 'GPT-4.1'):
            snapshot = archive / rel_old
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, snapshot)
            archived = str(snapshot.relative_to(root))
            if sha(snapshot) != before:
                raise RuntimeError(f'Snapshot inválido: {old}')
        new.parent.mkdir(parents=True, exist_ok=True)
        if change_model:
            workbook = load_workbook(old)
            sheet = workbook['Questions'] if 'Questions' in workbook else workbook.active
            header = [cell.value for cell in sheet[1]]
            column = header.index('model') + 1
            for row in range(2, sheet.max_row + 1):
                if sheet.cell(row, column).value != 'GPT-4.1':
                    raise ValueError(f'model inesperado: {old}:{row}')
                sheet.cell(row, column).value = 'gpt-4.1'
            workbook.save(new)
        elif old.name.endswith('.provenance.json') and old.parent.name == 'GPT-4.1':
            value = json.loads(old.read_text(encoding='utf-8'))
            value['model'] = 'gpt-4.1'
            if 'output_path' in value:
                value['output_path'] = str(rel_new).replace('.provenance.json', '.xlsx')
            if 'output_sha256' in value:
                value['output_sha256'] = sha(new.with_name(new.name.replace('.provenance.json', '.xlsx')))
            new.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        else:
            shutil.copy2(old, new)
        records.append({'old_path': str(rel_old), 'new_path': str(rel_new),
                        'old_sha256': before, 'new_sha256': sha(new),
                        'archive_path': archived})
    for old, _ in pairs:
        old.unlink()
    for folder in [teacher / 'GPT-4.1', *(results / name for name in RESULT_NAMES)]:
        folder.rmdir()
    identities = {
        'gpt-4.1': 'openai/gpt-4.1', 'gpt-4.1-mini': 'openai/gpt-4.1-mini',
        'sabia-4': 'maritaca/sabia-4', 'sabiazinho-4': 'maritaca/sabiazinho-4',
        'nemotron-3.5-bolt-e4b': 'nvidia/nemotron-3.5-bolt-e4b',
        'nemotron-3.5-lightning-30b-a3b': 'nvidia/nemotron-3.5-lightning-30b-a3b',
    }
    for folder, full_id in identities.items():
        if model_name(full_id) != folder:
            raise ValueError(full_id)
        (results / folder / 'model_identity.json').write_text(
            json.dumps({'model_id': full_id}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (teacher / 'gpt-4.1/model_identity.json').write_text('{"model_id": "gpt-4.1"}\n', encoding='utf-8')
    nim_attempts = root / 'data/batches/answers-nim'
    directories = []
    for old, new in RESULT_NAMES.items():
        if not old.startswith('nvidia-'):
            continue
        source, destination = nim_attempts / old, nim_attempts / new
        if source.is_dir():
            if destination.exists():
                raise FileExistsError(destination)
            source.rename(destination)
            directories.append({'old_path': str(source.relative_to(root)),
                                'new_path': str(destination.relative_to(root))})
    manifest_path.write_text(json.dumps({'migration': 'model_id_naming',
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'rule': 'basename of API model ID, lower case; model column is question generator',
        'files': records, 'directories': directories}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Migrated {len(records)} files; archived {sum(bool(x["archive_path"]) for x in records)} originals.')


if __name__ == '__main__':
    main()
