import ast
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CURRENT = ROOT / 'data/drive/Answer Questions Local.ipynb'
BEFORE = ROOT / 'data/provenance/notebook_cleanup_20261202/before/drive.ipynb'


def code_cells(path):
    return [''.join(c['source']) for c in json.loads(path.read_text())['cells'] if c['cell_type'] == 'code']


def functions(path):
    return {node.name: ast.dump(node) for source in code_cells(path)
            for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)}


def test_single_configuration_no_duplicate_cells_or_functions():
    sources = code_cells(CURRENT)
    trees = [ast.parse(source) for source in sources]
    assert len(sources) == len(set(ast.dump(tree) for tree in trees))
    names = [node.name for tree in trees for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    assert all(count == 1 for count in Counter(names).values())
    config = [source for source in sources if 'MODEL_ID =' in source]
    assert len(config) == 1
    current_ns, before_ns = {}, {}
    exec(config[0], current_ns)
    for source in code_cells(BEFORE):
        if 'MODEL_ID =' in source:
            exec(source, before_ns)
    for name in ['MODEL_ID', 'MODEL_REVISION', 'GPU_PROFILE', 'ENGINE_OPTIONS', 'BATCH_SIZE',
                 'BATCH_SIZES', 'GPU_PROFILES', 'CHAT_TEMPLATE_OPTIONS', 'PROJECT_ROOT']:
        assert current_ns[name] == before_ns[name]
    assert sum('torch.cuda.is_available()' in source for source in sources) == 1


def test_no_pending_skips_all_inference_setup_and_execution():
    sources = [s for s in code_cells(CURRENT) if s.startswith('if PENDING_COUNT:')]
    assert len(sources) == 3  # dependências, carregamento, inferência
    context = {'PENDING_COUNT': 0}
    for source in sources:
        exec(source, context)
    assert 'torch' not in context and 'LLM' not in context and 'engine' not in context
    assert 'subprocess' not in context


def test_cell_order_and_function_bodies_preserved():
    old, new = functions(BEFORE), functions(CURRENT)
    for name in ["next_params", "infer_batch", "parse_answer"]:
        assert old[name] == new[name]
    sources = code_cells(CURRENT)
    def index(term):return next(i for i,s in enumerate(sources) if term in s)
    assert index('MODEL_ID =') < index('basic_check =') < index('drive.mount(')
    assert index('basic_check =') < index('def read_exams(') < index('PENDING_IDS = resume_plan(')
    assert index('PENDING_IDS = resume_plan(') < index('cutlass_check =') < index('engine = LLM(')
    assert index('engine = LLM(') < index('\n    run_campaign(folder, config, inputs, exams, infer_batch,')
