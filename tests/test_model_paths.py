import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from src.datasets import HISTORICAL, teacher_dir
from src.model_paths import claim_model_folder, migrated_equivalent, migrated_path, model_name


class ModelPathTests(unittest.TestCase):
    def test_api_basename_and_collision(self):
        self.assertEqual(model_name('nvidia/Nemotron-3.5-Bolt-E4B'), 'nemotron-3.5-bolt-e4b')
        self.assertEqual(model_name('gpt-4.1'), 'gpt-4.1')
        with self.assertRaises(ValueError):
            model_name('provider/model with spaces')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            folder = Path(tmp) / 'gpt-4.1'
            claim_model_folder(folder, 'openai/gpt-4.1')
            claim_model_folder(folder, 'openai/gpt-4.1')
            with self.assertRaisesRegex(ValueError, 'Colisão'):
                claim_model_folder(folder, 'other/gpt-4.1')
            self.assertEqual(json.loads((folder / 'model_identity.json').read_text())['model_id'],
                             'openai/gpt-4.1')

    def test_existing_manifest_paths_map_only_recorded_hashes(self):
        root = Path.cwd()
        old = root / 'data/Teacher Questions/2025/GPT-4.1/GPT-4.1_half_1.xlsx'
        new = teacher_dir(root, HISTORICAL) / 'gpt-4.1/gpt-4.1_half_1.xlsx'
        new_sha = hashlib.sha256(new.read_bytes()).hexdigest()
        migration = json.loads((root / 'data/provenance/model_id_naming_20261113.json').read_text())
        entry = next(x for x in migration['files'] if x['old_path'] == str(old.relative_to(root)))
        self.assertEqual(migrated_path(root, old), new)
        self.assertTrue(migrated_equivalent(root, old, entry['old_sha256'], new,
                                            new_sha))
        self.assertFalse(migrated_equivalent(root, old, 'wrong', new,
                                             new_sha))

    def test_nim_result_paths_resolve_both_migrations(self):
        root = Path.cwd()
        nim = json.loads((root / 'data/provenance/nim_result_names_20261113.json').read_text())
        entry = next(item for item in nim['files'] if 'bolt-e4b_original__' in item['old_path'])
        old = root / entry['old_path']
        new = root / entry['new_path']
        self.assertEqual(migrated_path(root, old), new)
        first = json.loads((root / 'data/provenance/model_id_naming_20261113.json').read_text())
        earlier = next(item for item in first['files'] if item['new_path'] == entry['old_path'])
        self.assertEqual(migrated_path(root, root / earlier['old_path']), new)
        self.assertTrue(new.is_file())


if __name__ == '__main__':
    unittest.main()
