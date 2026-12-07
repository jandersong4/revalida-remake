import fcntl
import os
from pathlib import Path

from dotenv import load_dotenv
from src import nim_question_generation as nim

root = Path.cwd()
with (root / 'output/nim-half.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    load_dotenv(root / '.env', override=False)
    if not os.getenv('NVIDIA_NIM_KEY'):
        raise RuntimeError('NVIDIA_NIM_KEY ausente')
    campaigns = {}
    for version in ('half_1', 'half_2'):
        folder, _ = nim.paths(root, nim.BOLT, version)
        if not (folder / 'campaign.json').is_file():
            raise FileNotFoundError(folder / 'campaign.json')
        campaigns[version] = nim.prepare(root, model=nim.BOLT, version=version, max_retries=10)
        state = nim.report(folder)
        print(version, folder, 'aceitas', state['accepted'], 'pendentes', len(state['pending']))
    for version, folder in campaigns.items():
        print('Iniciando', version)
        def progress(qid, item):
            print(version, qid, item['state'], item['attempts'])
        state = nim.run_pass(folder, on_progress=progress)
        print('Passagem concluída', version, 'aceitas', state['accepted'], 'pendentes', len(state['pending']))
