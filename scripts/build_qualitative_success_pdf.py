#!/usr/bin/env python3
"""Review unanimous correct answers for the 2025 slice of sample_questions."""

from __future__ import annotations

import json
import html
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A2
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

import build_qualitative_review_pdf as base


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/results/sample_questions"
COHORT = ROOT / "data/sample_questions.xlsx"
OUT = ROOT / "output/pdf/revisao_qualitativa_acertos_unanimes_2025_sample.pdf"
PROVENANCE = OUT.with_suffix(".provenance.json")
VERSIONS = base.VERSIONS
MODELS = [
    "gemma-2-9b-it",
    "gpt-4.1",
    "gpt-4.1-mini",
    "mistral-small-24b-instruct-2501-quantized.w4a16",
    "nemotron-3.5-bolt-e4b",
    "nemotron-3.5-lightning-30b-a3b",
    "qwen2.5-14b-instruct",
    "qwen2.5-7b-instruct",
    "sabia-4",
    "sabiazinho-4",
]
PAGE_W, PAGE_H = A2
NAVY, INK, MUTED, BLUE, PALE, BORDER, WHITE = (
    base.NAVY, base.INK, base.MUTED, base.BLUE, base.PALE, base.BORDER, base.WHITE
)
GREEN = colors.HexColor("#16715D")
GREEN_LIGHT = colors.HexColor("#E7F4EF")
TEAL = colors.HexColor("#62C6AA")
CJK_RUN = re.compile(r"([\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]+)")


def draw_para(c, p, x, top, width):
    _, height = p.wrap(width, PAGE_H)
    p.drawOn(c, x, top - height)
    return height


def rationale_para(value, font_size):
    source = base.clean_text(value)
    if not CJK_RUN.search(source):
        return base.para(source, font_size, font_size * 1.31)
    markup = html.escape(source).replace("\n", "<br/>")
    markup = CJK_RUN.sub(r'<font name="DroidFallback">\1</font>', markup)
    style = ParagraphStyle(
        "rationale-cjk",
        fontName="DV",
        fontSize=font_size,
        leading=font_size * 1.31,
        textColor=INK,
        alignment=TA_LEFT,
        splitLongWords=1,
        spaceBefore=0,
        spaceAfter=0,
    )
    return Paragraph(markup, style)


def read_cohort():
    rows = list(load_workbook(COHORT, read_only=True, data_only=True).active.values)
    header = list(rows[0])
    required = {"question ID", "Revalida ID", "categoria", "correct_option"}
    if not required.issubset(header):
        raise ValueError("The sample_questions source is missing cohort fields")
    all_rows = [dict(zip(header, row)) for row in rows[1:] if any(value is not None for value in row)]
    cohort = {
        base.clean_text(row["question ID"]): row
        for row in all_rows
        if base.clean_text(row["Revalida ID"]) == "2025"
    }
    if len(all_rows) != 432 or len(cohort) != 85:
        raise ValueError("Expected 432 sample items, including 85 from 2025")
    if any(not qid.startswith("revalida_2025_") for qid in cohort):
        raise ValueError("Cohort ID and year disagree")
    return cohort, {base.clean_text(row["question ID"]) for row in all_rows}


def load_results(cohort, all_ids):
    expected = {RESULTS / model / f"{model}_{version}.xlsx" for model in MODELS for version in VERSIONS}
    found = set(RESULTS.glob("*/*.xlsx"))
    if expected != found:
        raise ValueError(f"Unexpected result inventory: missing={expected-found}; extra={found-expected}")
    by = {}
    source_files = [{"path": str(COHORT.relative_to(ROOT)), "sha256": base.sha256(COHORT)}]
    missing_answers = {}
    for model in MODELS:
        for version in VERSIONS:
            path = RESULTS / model / f"{model}_{version}.xlsx"
            rows = list(load_workbook(path, read_only=True, data_only=True).active.values)
            header = list(rows[0])
            required = {"question ID", "Revalida ID", "question", "correct_answer", "answer", "justification", "Version"}
            if not required.issubset(header):
                raise ValueError(f"Missing result columns in {path}")
            values = [dict(zip(header, row)) for row in rows[1:] if any(value is not None for value in row)]
            index = {base.clean_text(row["question ID"]): row for row in values}
            if len(values) != 432 or set(index) != all_ids:
                raise ValueError(f"Result IDs do not match the sample source: {path}")
            for qid, row in index.items():
                year = base.clean_text(row["Revalida ID"])
                if qid in cohort and year != "2025":
                    raise ValueError(f"2025 year mismatch: {path} / {qid}")
                if row["Version"] != version:
                    raise ValueError(f"Version mismatch: {path} / {qid}")
                if base.clean_text(row["correct_answer"]) not in ("A", "B", "C", "D"):
                    raise ValueError(f"Invalid reference answer: {path} / {qid}")
                if base.clean_text(row["answer"]) not in ("", "A", "B", "C", "D", "E"):
                    raise ValueError(f"Invalid model answer: {path} / {qid}")
                if qid in cohort and version == "original":
                    if base.clean_text(row["correct_answer"]) != base.clean_text(cohort[qid]["correct_option"]):
                        raise ValueError(f"Original answer key differs from source: {path} / {qid}")
            by[model, version] = index
            source_files.append({"path": str(path.relative_to(ROOT)), "sha256": base.sha256(path)})
            missing_answers[f"{model}/{version}"] = sum(
                not base.clean_text(index[qid]["answer"]) or not base.clean_text(index[qid]["justification"])
                for qid in cohort
            )
    for version in VERSIONS:
        for qid in cohort:
            for column in ("Revalida ID", "question", "correct_answer", "model"):
                vals = {base.clean_text(by[model, version][qid].get(column)) for model in MODELS}
                if len(vals) != 1:
                    raise ValueError(f"Cross-model mismatch: {version}/{qid}/{column}")
    selected = {}
    for version in VERSIONS:
        selected[version] = sorted(
            (
                qid for qid in cohort
                if all(
                    base.clean_text(by[model, version][qid]["answer"])
                    == base.clean_text(by[model, version][qid]["correct_answer"])
                    and bool(base.clean_text(by[model, version][qid]["justification"]))
                    for model in MODELS
                )
            ),
            key=lambda qid: int(qid.rsplit("_", 1)[1]),
        )
    return by, selected, source_files, missing_answers


def draw_section(c, version, ids, page_no):
    c.setFillColor(NAVY)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(GREEN)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV-Bold", 14)
    c.drawString(55, PAGE_H - 115, "REVISÃO QUALITATIVA / REVALIDA 2025")
    c.setFillColor(WHITE)
    c.setFont("DV-Bold", 45)
    c.drawString(53, PAGE_H - 214, version)
    c.setFont("DV", 17)
    c.drawString(56, PAGE_H - 253, base.VERSION_NAMES[version])
    c.setFillColor(TEAL)
    c.setFont("DV-Bold", 72)
    c.drawString(48, PAGE_H - 395, str(len(ids)).zfill(2))
    c.setFont("DV", 15)
    c.drawString(170, PAGE_H - 373, "questões acertadas pelos dez modelos")
    c.drawString(170, PAGE_H - 398, "nesta versão")
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, PAGE_H - 442, PAGE_W - 55, PAGE_H - 442)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV-Bold", 11)
    c.drawString(55, PAGE_H - 482, "IDS SELECIONADOS")
    ids_text = "  ·  ".join(qid.rsplit("_", 1)[1] for qid in ids)
    p = base.para(ids_text, 14, 24, WHITE)
    draw_para(c, p, 55, PAGE_H - 502, PAGE_W - 110)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV", 9)
    c.drawString(55, 42, "Critério: dez respostas iguais ao gabarito de referência, com justificativas presentes.")
    c.drawRightString(PAGE_W - 55, 42, f"{page_no:03d}")
    c.showPage()


def item_measure(row, by, version, qid, font_size):
    question = base.para(row["question"], font_size + 0.8, (font_size + 0.8) * 1.34)
    _, question_h = question.wrap(PAGE_W - 134, PAGE_H)
    col_w = (PAGE_W - 2 * 53 - 10) / 2
    cards = []
    for model in MODELS:
        response = by[model, version][qid]
        p = rationale_para(response["justification"], font_size)
        _, h = p.wrap(col_w - 24, PAGE_H)
        cards.append((model, response, p, 31 + h))
    row_heights = [max(cards[i][3], cards[i + 1][3]) for i in range(0, len(cards), 2)]
    # Header, question, response heading, five card rows, footer.
    needed = 96 + (32 + question_h) + 28 + 11 + sum(row_heights) + 5 * 7 + 40
    return question, question_h, cards, row_heights, needed


def draw_item(c, version, qid, by, cohort, item_no, item_total, page_no):
    row = by[MODELS[0], version][qid]
    for font_size in (12.0, 11.7, 11.4, 11.1, 10.8, 10.5, 10.3):
        question, qh, cards, row_heights, needed = item_measure(row, by, version, qid, font_size)
        if needed <= PAGE_H:
            break
    else:
        raise ValueError(f"Item does not fit one A2 page: {version}/{qid}; needed {needed:.1f}")
    c.setFillColor(WHITE)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 79, PAGE_W, 79, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV-Bold", 10)
    c.drawString(53, PAGE_H - 29, f"{version.upper()}  /  {item_no:02d} DE {item_total:02d}")
    c.setFillColor(WHITE)
    c.setFont("DV-Bold", 20)
    c.drawString(52, PAGE_H - 58, f"Questão {qid.rsplit('_', 1)[1]}")
    c.setFont("DV", 8.5)
    c.drawRightString(PAGE_W - 53, PAGE_H - 57, f"question ID: {qid}  |  Revalida ID: {row['Revalida ID']}")
    top = PAGE_H - 96
    qbox_h = 32 + qh
    c.setFillColor(PALE)
    c.roundRect(53, top - qbox_h, PAGE_W - 106, qbox_h, 9, fill=1, stroke=0)
    c.setFillColor(BLUE)
    c.setFont("DV-Bold", 8.8)
    c.drawString(67, top - 17, "ENUNCIADO E ALTERNATIVAS")
    c.setFillColor(NAVY)
    c.drawRightString(PAGE_W - 68, top - 17, f"GABARITO DE REFERÊNCIA  {row['correct_answer']}")
    draw_para(c, question, 67, top - 28, PAGE_W - 134)
    top -= qbox_h + 28
    c.setFillColor(NAVY)
    c.setFont("DV-Bold", 9)
    c.drawString(54, top, "RESPOSTAS E JUSTIFICATIVAS DOS DEZ MODELOS")
    c.setFillColor(MUTED)
    c.setFont("DV", 8)
    c.drawRightString(PAGE_W - 53, top, base.clean_text(cohort[qid]["categoria"]))
    top -= 11
    gap, col_w = 10, (PAGE_W - 2 * 53 - 10) / 2
    for row_idx, row_h in enumerate(row_heights):
        for col_idx in range(2):
            model, response, p, card_h = cards[2 * row_idx + col_idx]
            x = 53 + col_idx * (col_w + gap)
            bottom = top - row_h
            c.setFillColor(colors.HexColor("#F7F9FB") if row_idx % 2 == 0 else WHITE)
            c.setStrokeColor(BORDER)
            c.roundRect(x, bottom, col_w, row_h, 6, fill=1, stroke=1)
            c.setFillColor(NAVY)
            c.setFont("DV-Bold", 9.2)
            c.drawString(x + 11, top - 15, model)
            c.setFillColor(GREEN_LIGHT)
            c.roundRect(x + col_w - 42, top - 23, 31, 17, 6, fill=1, stroke=0)
            c.setFillColor(GREEN)
            c.setFont("DV-Bold", 9)
            c.drawCentredString(x + col_w - 26.5, top - 19, base.clean_text(response["answer"]))
            draw_para(c, p, x + 11, top - 27, col_w - 22)
        top -= row_h + 7
    if top < 35:
        raise ValueError(f"Footer overlap: {version}/{qid} at {top:.1f}")
    c.setStrokeColor(BORDER)
    c.line(53, 39, PAGE_W - 53, 39)
    c.setFillColor(MUTED)
    c.setFont("DV", 7.7)
    c.drawString(53, 25, "Acerto = resposta igual ao gabarito de referência; este documento não valida o conteúdo clínico.")
    c.drawRightString(PAGE_W - 53, 25, f"{page_no:03d}")
    c.showPage()


def draw_cover(c, selected):
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    c.setFillColor(NAVY)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(GREEN)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV-Bold", 14)
    c.drawString(55, PAGE_H - 118, "REVALIDA 2025  /  ANÁLISE EXPLORATÓRIA")
    c.setFillColor(WHITE)
    c.setFont("DV-Bold", 39)
    c.drawString(53, PAGE_H - 203, "Questões com acerto")
    c.drawString(53, PAGE_H - 257, "unânime dos modelos")
    p = base.para(
        "Recorte dos 85 itens de 2025 nas provas de 432 questões; respostas e justificativas de dez modelos reunidas para revisão qualitativa.",
        16, 24, colors.HexColor("#D4E5F0")
    )
    draw_para(c, p, 55, PAGE_H - 303, PAGE_W - 110)
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, PAGE_H - 393, PAGE_W - 55, PAGE_H - 393)
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV-Bold", 10)
    c.drawString(55, PAGE_H - 426, "ÍNDICE POR VERSÃO")
    page, y = 2, PAGE_H - 465
    for version in VERSIONS:
        count = len(selected[version])
        c.setFillColor(WHITE)
        c.setFont("DV-Bold", 13)
        c.drawString(55, y, version)
        c.setFillColor(colors.HexColor("#D4E5F0"))
        c.setFont("DV", 10.5)
        c.drawString(220, y, base.VERSION_NAMES[version])
        c.drawRightString(PAGE_W - 112, y, f"{count} questões")
        c.drawRightString(PAGE_W - 55, y, f"p. {page}")
        c.linkRect("", f"section_{version}", (50, y - 6, PAGE_W - 50, y + 15), relative=0, thickness=0)
        y -= 44
        page += 1 + count
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, y - 6, PAGE_W - 55, y - 6)
    p = base.para(
        "Critério: os dez modelos escolheram a letra de correct_answer e registraram justificativa. "
        "Itens com resposta ausente não são classificados como unânimes. "
        "A seleção não estabelece validade clínica ou qualidade da questão.",
        10.5, 17, colors.HexColor("#D4E5F0")
    )
    draw_para(c, p, 55, y - 30, PAGE_W - 110)
    c.setFillColor(TEAL)
    c.setFont("DV-Bold", 78)
    c.drawString(48, 210, str(sum(len(ids) for ids in selected.values())))
    c.setFont("DV", 15)
    c.drawString(222, 229, "ocorrências de questão e versão")
    c.drawString(222, 205, "para leitura individual")
    c.setFillColor(colors.HexColor("#C1E7D9"))
    c.setFont("DV", 9)
    c.drawString(55, 44, f"85 itens de 2025  ·  10 respondentes  ·  7 versões  ·  {now:%d/%m/%Y}")
    c.drawRightString(PAGE_W - 55, 44, "001")
    c.showPage()


def main():
    pdfmetrics.registerFont(TTFont("DV", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("DV-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    pdfmetrics.registerFont(TTFont("DroidFallback", "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-Bold")
    cohort, all_ids = read_cohort()
    by, selected, source_files, missing_answers = load_results(cohort, all_ids)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(OUT), pagesize=(PAGE_W, PAGE_H), pageCompression=1)
    c.setTitle("Revalida 2025 | Questões com acerto unânime por versão")
    c.setAuthor("Projeto revalida-remake")
    c.setSubject("Revisão qualitativa exploratória de respostas de dez modelos")
    c.bookmarkPage("cover")
    draw_cover(c, selected)
    page_no = 2
    for version in VERSIONS:
        c.bookmarkPage(f"section_{version}")
        c.addOutlineEntry(f"{version} - {len(selected[version])} questões", f"section_{version}", level=0)
        draw_section(c, version, selected[version], page_no)
        page_no += 1
        for item_no, qid in enumerate(selected[version], 1):
            key = f"{version}_{qid}"
            c.bookmarkPage(key)
            c.addOutlineEntry(f"Questão {qid.rsplit('_', 1)[1]}", key, level=1)
            draw_item(c, version, qid, by, cohort, item_no, len(selected[version]), page_no)
            page_no += 1
    c.save()
    report = {
        "created_local_date": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "purpose": "Exploratory qualitative review; not clinical validation",
        "source_dataset": "sample_questions (432 items, 2021-2025)",
        "cohort_rule": "Select only the 85 question ID / Revalida ID pairs with Revalida ID = 2025 in data/sample_questions.xlsx.",
        "selection_rule": "For each version, include an item iff all ten answer values equal correct_answer and all ten justifications are present.",
        "sort_rule": "Numeric suffix of question ID ascending within each version.",
        "models": MODELS,
        "versions": VERSIONS,
        "missing_answer_or_justification_counts_2025": missing_answers,
        "selected_question_ids_by_version": selected,
        "source_files": source_files,
        "generators": [
            {"path": str(Path(__file__).relative_to(ROOT)), "sha256": base.sha256(Path(__file__))},
            {"path": str(Path(base.__file__).relative_to(ROOT)), "sha256": base.sha256(Path(base.__file__))},
        ],
        "pdf": {"path": str(OUT.relative_to(ROOT)), "sha256": base.sha256(OUT), "pages": page_no - 1},
    }
    PROVENANCE.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"pdf": str(OUT), "pages": page_no - 1, "counts": {v: len(selected[v]) for v in VERSIONS}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
