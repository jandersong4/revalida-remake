"""Canonical model paths and the recorded 2025 naming migration."""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.datasets import TEACHER_MIGRATION


MIGRATION = Path('data/provenance/model_id_naming_20261113.json')
NIM_RESULT_MIGRATION = Path('data/provenance/nim_result_names_20261113.json')
CATEGORY_PROPAGATION = Path('data/provenance/category_propagation_20261117/manifest.json')
SAFE_ID = re.compile(r'[a-z0-9][a-z0-9._-]*\Z')


def model_name(model_id: str) -> str:
    """Use the API ID without its provider prefix, retaining its literal spelling."""
    if not isinstance(model_id, str) or not model_id or model_id.endswith('/'):
        raise ValueError('ID de modelo inválido.')
    name = model_id.rsplit('/', 1)[-1].lower()
    if not SAFE_ID.fullmatch(name):
        raise ValueError(f'ID de modelo não pode nomear uma pasta: {model_id}')
    return name


def claim_model_folder(folder: Path, model_id: str) -> None:
    """Fail closed if another full API ID already owns this basename."""
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / 'model_identity.json'
    if marker.exists():
        recorded = json.loads(marker.read_text(encoding='utf-8'))['model_id']
        if recorded != model_id:
            raise ValueError(f'Colisão de IDs de modelo em {folder}: {recorded} / {model_id}')
        return
    for registry in folder.glob('*.json'):
        if registry.name == marker.name:
            continue
        try:
            payload = json.loads(registry.read_text(encoding='utf-8'))
            recorded = payload.get('model')
            if recorded and '/' not in recorded and payload.get('provider'):
                recorded = f"{payload['provider']}/{recorded}"
        except (ValueError, OSError, AttributeError):
            continue
        if recorded and recorded != model_id:
            raise ValueError(f'Colisão de IDs de modelo em {folder}: {recorded} / {model_id}')
    try:
        with marker.open('x', encoding='utf-8') as stream:
            json.dump({'model_id': model_id}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    except FileExistsError:
        claim_model_folder(folder, model_id)


def migrated_record(root: Path, stored: str | Path) -> dict | None:
    path = root / MIGRATION
    if not path.is_file():
        return None
    target = Path(stored)
    target = target if target.is_absolute() else root / target
    for item in json.loads(path.read_text(encoding='utf-8'))['files']:
        if target == root / item['old_path']:
            return item
    return None


def teacher_move(root: Path, path: Path) -> dict | None:
    manifest = root / TEACHER_MIGRATION
    if not manifest.is_file():
        return None
    return next((entry for entry in json.loads(manifest.read_text(encoding='utf-8'))['files']
                 if root / entry['old_path'] == path), None)


def _moved_teacher_path(root: Path, path: Path) -> Path:
    move = teacher_move(root, path)
    return root / move['resolved_path'] if move else path


def migrated_path(root: Path, stored: str | Path) -> Path:
    item = migrated_record(root, stored)
    current = root / item['new_path'] if item else Path(stored)
    manifest = root / NIM_RESULT_MIGRATION
    if manifest.is_file():
        absolute = current if current.is_absolute() else root / current
        for entry in json.loads(manifest.read_text(encoding='utf-8'))['files']:
            if absolute == root / entry['old_path']:
                return root / entry['new_path']
    return _moved_teacher_path(root, current)


def category_record(root: Path, path: Path) -> dict | None:
    manifest = root / CATEGORY_PROPAGATION
    if manifest.is_file():
        return next((item for item in json.loads(manifest.read_text(encoding='utf-8'))['files']
                     if root / item['path'] == path), None)
    return None


def migrated_equivalent(root: Path, stored: str | Path, old_sha: str,
                        current: Path, current_sha: str) -> bool:
    item = migrated_record(root, stored)
    path = Path(stored)
    if item and item['old_sha256'] == old_sha:
        path, old_sha = root / item['new_path'], item['new_sha256']
    if _moved_teacher_path(root, path) != current:
        return False
    if old_sha == current_sha:
        return True
    category = category_record(root, path)
    return bool(category and category['before_sha256'] == old_sha
                and category['after_sha256'] == current_sha)


def historical_input(root: Path, stored: str | Path, expected_sha: str) -> Path | None:
    """Find the immutable input underlying a historical manifest."""
    item = migrated_record(root, stored)
    if item and item['old_sha256'] == expected_sha and item.get('archive_path'):
        return root / item['archive_path']
    category = category_record(root, Path(stored))
    if category and category['before_sha256'] == expected_sha:
        return root / category['backup']
    move = teacher_move(root, Path(stored))
    if move and move['sha256'] == expected_sha:
        return root / move['archive_path']
    return None
