"""Prepare the descriptive result matrix for the presentation.

Reads the existing result workbooks without changing them.
"""

import hashlib
import json
import re
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/results/2025"
OUT = ROOT / ".deck-build/results-2025.json"
VERSIONS = ["shift1", "shift1_e", "original", "original_e", "from_answers"]
MODELS = ["gpt-4.1-mini", "gpt-4.1"]
E_VERSIONS = {"shift1_e", "original_e"}


def item_number(qid):
    match = re.search(r"(\d+)$", qid)
    if not match:
        raise ValueError(f"question ID without numeric suffix: {qid}")
    return int(match.group(1))


files = {}
rows = {}
all_ids = None
for model in MODELS:
    rows[model] = {}
    for version in VERSIONS:
        path = RESULTS / f"{model}_{version}.xlsx"
        if not path.is_file():
            raise FileNotFoundError(path)
        df = pd.read_excel(path, dtype={"question ID": str})
        required = {"question ID", "Revalida ID", "correct_answer", "answer"}
        if not required.issubset(df.columns):
            raise ValueError(f"Missing columns in {path}: {sorted(required - set(df.columns))}")
        if len(df) != 85 or df["question ID"].isna().any() or df["question ID"].duplicated().any():
            raise ValueError(f"Expected 85 unique question IDs in {path}")
        ids = set(df["question ID"])
        if all_ids is None:
            all_ids = ids
        elif ids != all_ids:
            raise ValueError(f"ID set differs in {path}")
        file_rows = {}
        for record in df.to_dict("records"):
            qid = record["question ID"]
            key = str(record["correct_answer"]).strip().upper()
            answer = str(record["answer"]).strip().upper()
            valid_answers = set("ABCDE") if version in E_VERSIONS else set("ABCD")
            if key not in set("ABCD") or answer not in valid_answers:
                status = "invalid"
            elif answer == "E":
                status = "e"
            elif answer == key:
                status = "correct"
            else:
                status = "wrong"
            file_rows[qid] = status
        rows[model][version] = file_rows
        files[f"{model}_{version}"] = {
            "path": str(path.relative_to(ROOT)),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "correct": sum(v == "correct" for v in file_rows.values()),
            "chose_e": sum(v == "e" for v in file_rows.values()),
        }

ordered_ids = sorted(all_ids, key=lambda qid: (item_number(qid), qid))
OUT.write_text(json.dumps({"question_ids": ordered_ids, "files": files, "statuses": rows}, ensure_ascii=False, indent=2))
print(OUT)
for name, details in files.items():
    print(name, details["correct"], details["chose_e"])
