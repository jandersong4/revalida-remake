"""Counting and pairing checks for the descriptive option-E notebook."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.option_e_analysis import IDS, compare_e, read_panel, summarize, transitions_to_e


class OptionETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd() / "data/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        directory = self.root / "data/results/sample_questions/responder"
        directory.mkdir(parents=True)
        (self.root / "data/sample_questions.csv").write_text(
            "question ID,Revalida ID\nq1,2025\nq2,2024\nq3,2023\n", encoding="utf-8")
        self.frames = {}
        for version, answers in [("original_e", ["E", "A", "A"]),
                                 ("shift1_e", ["A", "E", "A"])]:
            path = directory / f"responder_{version}.xlsx"
            path.write_bytes(version.encode())  # parser is mocked; no workbook authoring
            self.frames[version] = pd.DataFrame({
                "question ID": ["q1", "q2", "q3"], "Revalida ID": ["2025", "2024", "2023"],
                "question": ["Question\nE) Nenhuma"] * 3, "answer": answers,
                "correct_answer": ["A"] * 3, "Version": [version] * 3,
                "model": ["generator"] * 3,
            }).astype("string")

    def load(self):
        def parse(stream, **kwargs):
            return self.frames[stream.getvalue().decode()].copy()
        with patch("src.option_e_analysis.pd.read_excel", side_effect=parse):
            return read_panel(self.root, "sample_questions", versions=["original_e", "shift1_e"])

    def test_common_panel_excludes_invalid_in_any_combination(self):
        self.frames["shift1_e"].loc[2, "answer"] = "texto inválido"
        bundle = self.load()
        self.assertEqual(bundle["n"], 2)
        self.assertEqual(len(bundle["excluded"]), 2)
        self.assertEqual(set(bundle["panel"]["question ID"]), {"q1", "q2"})
        summary = summarize(bundle["panel"])
        self.assertEqual(summary["n_e"].tolist(), [1, 1])
        self.assertEqual(summary["taxa_e_observada"].tolist(), [.5, .5])
        self.assertEqual(set(bundle["panel"]["modelo"]), {"responder"})
        self.assertEqual(set(bundle["panel"]["gerador"]), {"generator"})

    def test_pairing_uses_both_ids_and_ignores_row_order(self):
        self.frames["shift1_e"] = self.frames["shift1_e"].iloc[::-1].reset_index(drop=True)
        bundle = self.load()
        row = compare_e(bundle["panel"]).iloc[0]
        self.assertEqual(row["itens_pareados"], 3)
        self.assertEqual(row["e_em_ambas"], 0)
        self.assertEqual(row["e_so_original"], 1)
        self.assertEqual(row["e_so_shift1"], 1)
        self.assertEqual(row["sem_e_em_ambas"], 1)
        self.frames["shift1_e"].loc[0, "Revalida ID"] = "2025"
        with self.assertRaisesRegex(ValueError, "não pertence"):
            self.load()

    def test_missing_duplicate_and_inconsistent_sources_fail(self):
        directory = self.root / "data/results/sample_questions/responder"
        replica = directory / "responder_original_e__run2.xlsx"
        replica.write_bytes(b"original_e")
        with self.assertRaisesRegex(ValueError, "Réplica ambígua"):
            self.load()
        replica.unlink()
        path = directory / "responder_shift1_e.xlsx"
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Faltam arquivos"):
            self.load()
        path.write_bytes(b"shift1_e")
        self.frames["shift1_e"].loc[0, "Version"] = "original_e"
        with self.assertRaisesRegex(ValueError, "Version diverge"):
            self.load()

    def test_offering_and_duplicate_ids_are_validated(self):
        self.frames["original_e"].loc[0, "question"] = "Question A) Answer"
        with self.assertRaisesRegex(ValueError, "Apresentação"):
            self.load()
        self.frames["original_e"].loc[0, "question"] = "Question\nE) Nenhuma"
        self.frames["original_e"].loc[1, IDS] = ["q1", "2025"]
        with self.assertRaisesRegex(ValueError, "duplicados"):
            self.load()

    def test_structural_zero_is_not_an_offered_e_rate(self):
        panel = self.load()["panel"].copy()
        panel["e_oferecida"] = False
        panel["escolheu_e"] = False
        panel["versao"] = "original"
        # Summarize one result instead of duplicating model × item observations.
        panel = panel.drop_duplicates(["modelo", *IDS])
        row = summarize(panel).iloc[0]
        self.assertEqual(row["taxa_e_observada"], 0)
        self.assertTrue(pd.isna(row["taxa_e_oferecida"]))

    def test_transitions_and_reference_consistency(self):
        added = self.load()["panel"].query("versao == 'original_e'").copy()
        base = added.copy()
        base["versao"] = "original"
        base["answer"] = ["A", "B", "A"]
        base["concorda_gabarito"] = [True, False, True]
        panel = pd.concat([added, base], ignore_index=True)
        detail = transitions_to_e(panel)
        self.assertEqual(detail["categoria"].value_counts().to_dict(),
                         {"Não escolheu E": 2, "Concordava → E": 1})
        panel.loc[panel["versao"].eq("original"), "correct_answer"] = "B"
        with self.assertRaisesRegex(ValueError, "Gabarito mudou"):
            transitions_to_e(panel)

    def test_notebook_heatmap_accepts_nullable_numeric_columns(self):
        """Exercise the actual notebook cell with the pandas dtype that failed."""
        import json
        import numpy as np
        import matplotlib.pyplot as plt
        from src.option_e_analysis import E_VERSIONS, LABELS

        notebook = json.loads((Path.cwd() / "Escolha da alternativa E.ipynb").read_text())
        cell = next(c for c in notebook["cells"]
                    if c["cell_type"] == "code" and "np.ma.masked_invalid" in "".join(c["source"]))
        summary = pd.DataFrame({
            "modelo": ["respondente", "respondente"],
            "versao": ["original", "original_e"],
            "taxa_e_observada": pd.Series([0, .5], dtype="Float64"),
        })
        figures = []
        namespace = {"np": np, "plt": plt, "LABELS": LABELS, "E_VERSIONS": E_VERSIONS,
                     "bundles": {"teste": {"summary": summary, "models": ["respondente"],
                                            "versions": ["original", "original_e"], "n": 2}},
                     "show_figure": lambda fig, *_: figures.append(fig)}
        try:
            exec("".join(cell["source"]), namespace)
            self.assertEqual(len(figures), 1)
            values = figures[0].axes[0].images[0].get_array()
            self.assertEqual(values.dtype.kind, "f")
            self.assertTrue(np.ma.is_masked(values[0, 0]))
            self.assertEqual(values[0, 1], 50)
        finally:
            for fig in figures:
                plt.close(fig)


if __name__ == "__main__":
    unittest.main()
