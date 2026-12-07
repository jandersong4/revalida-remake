#!/usr/bin/env python3
"""Build a traceable, one-item-per-page qualitative review of unanimous errors."""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A3
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/results/2025"
OUT = ROOT / "output/pdf/revisao_qualitativa_erros_unanimes_2025.pdf"
PROVENANCE = OUT.with_suffix(".provenance.json")
VERSIONS = ["original", "original_e", "shift1", "shift1_e", "from_answers", "half_1", "half_2"]
MODELS = [
    "gpt-4.1",
    "gpt-4.1-mini",
    "sabia-4",
    "sabiazinho-4",
    "nemotron-3.5-bolt-e4b",
    "nemotron-3.5-lightning-30b-a3b",
]
VERSION_NAMES = {
    "original": "Prova original - A-D",
    "original_e": "Prova original - A-E",
    "shift1": "Contrafactual shift1 - A-D",
    "shift1_e": "Contrafactual shift1 - A-E",
    "from_answers": "Gerada a partir das alternativas",
    "half_1": "Gerada a partir da primeira metade",
    "half_2": "Gerada a partir da segunda metade",
}

PAGE_W, PAGE_H = A3
NAVY = colors.HexColor("#10263F")
INK = colors.HexColor("#203047")
MUTED = colors.HexColor("#607186")
BLUE = colors.HexColor("#2674A8")
PALE = colors.HexColor("#F0F6FA")
BORDER = colors.HexColor("#D9E3EB")
RED = colors.HexColor("#A73532")
RED_PALE = colors.HexColor("#FCEDEA")
WHITE = colors.white


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_text(value: object) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or "")).strip()


def para(text: str, font_size: float, leading: float, color=INK, bold=False) -> Paragraph:
    markup = html.escape(clean_text(text)).replace("\n", "<br/>")
    style = ParagraphStyle(
        "body",
        fontName="DV-Bold" if bold else "DV",
        fontSize=font_size,
        leading=leading,
        textColor=color,
        alignment=TA_LEFT,
        splitLongWords=1,
        spaceBefore=0,
        spaceAfter=0,
    )
    return Paragraph(markup, style)


def draw_para(c: canvas.Canvas, p: Paragraph, x: float, top: float, width: float) -> float:
    _, h = p.wrap(width, PAGE_H)
    p.drawOn(c, x, top - h)
    return h


def load_data():
    data = {}
    source_files = []
    expected = {RESULTS / m / f"{m}_{v}.xlsx" for m in MODELS for v in VERSIONS}
    found = set(RESULTS.glob("*/*.xlsx"))
    if expected != found:
        raise ValueError(f"Unexpected result inventory: missing={expected-found}; extra={found-expected}")
    for model in MODELS:
        for version in VERSIONS:
            path = RESULTS / model / f"{model}_{version}.xlsx"
            rows = list(load_workbook(path, read_only=True, data_only=True).active.values)
            headers = list(rows[0])
            required = {"question ID", "Revalida ID", "question", "correct_answer", "answer", "justification", "Version"}
            if not required.issubset(headers):
                raise ValueError(f"Missing columns in {path}")
            values = [dict(zip(headers, row)) for row in rows[1:]]
            index = {clean_text(row["question ID"]): row for row in values}
            if len(index) != 85 or len(values) != 85:
                raise ValueError(f"Expected 85 unique items in {path}")
            for qid, row in index.items():
                if not qid or not clean_text(row["Revalida ID"]):
                    raise ValueError(f"Missing ID in {path}")
                if row["Version"] != version:
                    raise ValueError(f"Version mismatch: {path} / {qid}")
                if clean_text(row["correct_answer"]) not in ("A", "B", "C", "D"):
                    raise ValueError(f"Invalid reference answer: {path} / {qid}")
                if clean_text(row["answer"]) not in ("A", "B", "C", "D", "E"):
                    raise ValueError(f"Missing or invalid answer: {path} / {qid}")
                if not clean_text(row["justification"]):
                    raise ValueError(f"Missing justification: {path} / {qid}")
            data[model, version] = index
            source_files.append({"path": str(path.relative_to(ROOT)), "sha256": sha256(path)})
    canonical_ids = set(data[MODELS[0], VERSIONS[0]])
    for version in VERSIONS:
        for model in MODELS:
            if set(data[model, version]) != canonical_ids:
                raise ValueError(f"Item ID mismatch: {model}/{version}")
        for qid in canonical_ids:
            for column in ("Revalida ID", "question", "correct_answer", "categoria"):
                values = {clean_text(data[model, version][qid].get(column)) for model in MODELS}
                if len(values) != 1:
                    raise ValueError(f"Cross-model source mismatch: {version}/{qid}/{column}")
    selected = {}
    for version in VERSIONS:
        selected[version] = sorted(
            (
                qid for qid in canonical_ids
                if all(
                    clean_text(data[model, version][qid]["answer"])
                    != clean_text(data[model, version][qid]["correct_answer"])
                    for model in MODELS
                )
            ),
            key=lambda qid: int(qid.rsplit("_", 1)[1]),
        )
    return data, selected, source_files


def section_page(c, version: str, ids: list[str], page_no: int):
    c.setFillColor(NAVY)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(BLUE)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#B9D7E8"))
    c.setFont("DV-Bold", 14)
    c.drawString(55, PAGE_H - 115, "REVISÃO QUALITATIVA / REVALIDA 2025")
    c.setFillColor(WHITE)
    c.setFont("DV-Bold", 45)
    c.drawString(53, PAGE_H - 214, version)
    c.setFont("DV", 17)
    c.drawString(56, PAGE_H - 253, VERSION_NAMES[version])
    c.setFillColor(colors.HexColor("#77B9DC"))
    c.setFont("DV-Bold", 72)
    c.drawString(48, PAGE_H - 395, str(len(ids)).zfill(2))
    c.setFont("DV", 15)
    c.drawString(170, PAGE_H - 373, "questões erradas pelos seis modelos")
    c.drawString(170, PAGE_H - 398, "nesta versão")
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, PAGE_H - 442, PAGE_W - 55, PAGE_H - 442)
    if ids:
        text = "  ·  ".join(qid.rsplit("_", 1)[1] for qid in ids)
        c.setFillColor(colors.HexColor("#B9D7E8"))
        c.setFont("DV-Bold", 11)
        c.drawString(55, PAGE_H - 482, "IDS SELECIONADOS")
        p = para(text, 14, 24, WHITE)
        draw_para(c, p, 55, PAGE_H - 502, PAGE_W - 110)
    else:
        p = para("Nenhuma questão satisfaz o critério de erro unânime nesta versão.", 17, 26, WHITE)
        draw_para(c, p, 55, PAGE_H - 500, PAGE_W - 110)
    c.setFillColor(colors.HexColor("#B9D7E8"))
    c.setFont("DV", 9)
    c.drawString(55, 42, "Critério: seis respostas diferentes do gabarito de referência, com justificativas presentes.")
    c.drawRightString(PAGE_W - 55, 42, f"{page_no:02d}")
    c.showPage()


def measure_item(row, responses, font_size):
    left = 53
    inner = PAGE_W - 2 * left - 28
    question = para(row["question"], font_size + 0.7, (font_size + 0.7) * 1.35)
    _, qh = question.wrap(inner, PAGE_H)
    cards = []
    for model, response in responses:
        p = para(response["justification"], font_size, font_size * 1.34)
        _, h = p.wrap(inner, PAGE_H)
        cards.append((model, response, p, h, 34 + h))
    total = 96 + (32 + qh) + 38 + sum(card[4] for card in cards) + 5 * 6 + 57
    return question, qh, cards, total


def item_page(c, version, qid, data, item_no, item_total, page_no):
    row = data[MODELS[0], version][qid]
    responses = [(model, data[model, version][qid]) for model in MODELS]
    for font_size in (10.3, 10.0, 9.7, 9.4, 9.1, 8.8, 8.5, 8.2, 7.9):
        question, qh, cards, total = measure_item(row, responses, font_size)
        if total <= PAGE_H:
            break
    else:
        raise ValueError(f"Item does not fit a single page: {version}/{qid}, height={total:.1f}")
    c.setFillColor(WHITE)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 79, PAGE_W, 79, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#B9D7E8"))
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
    c.setFont("DV-Bold", 8.8)
    c.drawRightString(PAGE_W - 68, top - 17, f"GABARITO DE REFERÊNCIA  {row['correct_answer']}")
    draw_para(c, question, 67, top - 28, PAGE_W - 134)
    top -= qbox_h + 28
    c.setFillColor(NAVY)
    c.setFont("DV-Bold", 9)
    c.drawString(54, top, "RESPOSTAS E JUSTIFICATIVAS")
    c.setFillColor(MUTED)
    c.setFont("DV", 8)
    c.drawRightString(PAGE_W - 53, top, clean_text(row.get("categoria")))
    top -= 11
    for ix, (model, response, p, h, card_h) in enumerate(cards):
        y = top - card_h
        c.setFillColor(colors.HexColor("#F7F9FB") if ix % 2 == 0 else WHITE)
        c.setStrokeColor(BORDER)
        c.roundRect(53, y, PAGE_W - 106, card_h, 6, fill=1, stroke=1)
        c.setFillColor(NAVY)
        c.setFont("DV-Bold", 8.8)
        c.drawString(65, top - 16, model)
        answer = clean_text(response["answer"])
        c.setFillColor(RED_PALE)
        c.roundRect(PAGE_W - 109, top - 24, 42, 18, 7, fill=1, stroke=0)
        c.setFillColor(RED)
        c.setFont("DV-Bold", 10)
        c.drawCentredString(PAGE_W - 88, top - 19, answer)
        draw_para(c, p, 65, top - 29, PAGE_W - 130)
        top = y - 6
    if top < 39:
        raise ValueError(f"Footer overlap: {version}/{qid} at {top:.1f}")
    c.setStrokeColor(BORDER)
    c.line(53, 39, PAGE_W - 53, 39)
    c.setFillColor(MUTED)
    c.setFont("DV", 7.7)
    c.drawString(53, 25, "Erro = resposta diferente do gabarito de referência; este documento não valida o conteúdo clínico.")
    c.drawRightString(PAGE_W - 53, 25, f"{page_no:02d}")
    c.showPage()


def cover_page(c, selected):
    c.setFillColor(NAVY)
    c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    c.setFillColor(BLUE)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#B9D7E8"))
    c.setFont("DV-Bold", 14)
    c.drawString(55, PAGE_H - 118, "REVALIDA 2025  /  ANÁLISE EXPLORATÓRIA")
    c.setFillColor(WHITE)
    c.setFont("DV-Bold", 39)
    c.drawString(53, PAGE_H - 203, "Questões com erro")
    c.drawString(53, PAGE_H - 257, "unânime dos modelos")
    p = para("Enunciados, alternativas, respostas e justificativas reunidos para revisão qualitativa.", 17, 25, colors.HexColor("#D4E5F0"))
    draw_para(c, p, 55, PAGE_H - 303, PAGE_W - 110)
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, PAGE_H - 393, PAGE_W - 55, PAGE_H - 393)
    c.setFillColor(colors.HexColor("#B9D7E8"))
    c.setFont("DV-Bold", 10)
    c.drawString(55, PAGE_H - 426, "ÍNDICE POR VERSÃO")
    page = 2
    y = PAGE_H - 465
    for version in VERSIONS:
        count = len(selected[version])
        c.setFillColor(WHITE)
        c.setFont("DV-Bold", 13)
        c.drawString(55, y, version)
        c.setFont("DV", 10.5)
        c.setFillColor(colors.HexColor("#D4E5F0"))
        c.drawString(220, y, VERSION_NAMES[version])
        c.drawRightString(PAGE_W - 112, y, f"{count} questões")
        c.drawRightString(PAGE_W - 55, y, f"p. {page}")
        c.linkRect("", f"section_{version}", (50, y - 6, PAGE_W - 50, y + 15), relative=0, thickness=0)
        y -= 44
        page += 1 + count
    c.setStrokeColor(colors.HexColor("#43617E"))
    c.line(55, y - 6, PAGE_W - 55, y - 6)
    p = para(
        "Critério por versão: os seis modelos escolheram uma letra diferente de correct_answer. "
        "As justificativas foram transcritas integralmente dos resultados. "
        "A seleção mede concordância com o gabarito registrado; não estabelece validade clínica.",
        10.5, 17, colors.HexColor("#D4E5F0")
    )
    draw_para(c, p, 55, y - 30, PAGE_W - 110)
    c.setFillColor(colors.HexColor("#B9D7E8"))
    c.setFont("DV", 9)
    c.drawString(55, 44, "85 itens pareados  ·  6 modelos respondentes  ·  7 versões  ·  17 nov 2026")
    c.drawRightString(PAGE_W - 55, 44, "01")
    c.showPage()


def main():
    pdfmetrics.registerFont(TTFont("DV", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("DV-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-Bold")
    data, selected, sources = load_data()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(OUT), pagesize=A3, pageCompression=1)
    c.setTitle("Revalida 2025 | Questões com erro unânime por versão")
    c.setAuthor("Projeto revalida-remake")
    c.setSubject("Revisão qualitativa exploratória de respostas de seis modelos")
    c.bookmarkPage("cover")
    cover_page(c, selected)
    page_no = 2
    for version in VERSIONS:
        c.bookmarkPage(f"section_{version}")
        c.addOutlineEntry(f"{version} - {len(selected[version])} questões", f"section_{version}", level=0)
        section_page(c, version, selected[version], page_no)
        page_no += 1
        for item_no, qid in enumerate(selected[version], 1):
            key = f"{version}_{qid}"
            c.bookmarkPage(key)
            c.addOutlineEntry(f"Questão {qid.rsplit('_', 1)[1]}", key, level=1)
            item_page(c, version, qid, data, item_no, len(selected[version]), page_no)
            page_no += 1
    c.save()
    provenance = {
        "created_local_date": datetime.now().astimezone().isoformat(),
        "purpose": "Exploratory qualitative review; not clinical validation",
        "selection_rule": "For each version, include an item iff all six answer values differ from correct_answer and are present.",
        "sort_rule": "Numeric suffix of question ID ascending within each version.",
        "models": MODELS,
        "versions": VERSIONS,
        "selected_question_ids_by_version": selected,
        "source_files": sources,
        "generator": {"path": str(Path(__file__).relative_to(ROOT)), "sha256": sha256(Path(__file__))},
        "pdf": {"path": str(OUT.relative_to(ROOT)), "sha256": sha256(OUT), "pages": page_no - 1},
    }
    PROVENANCE.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"pdf": str(OUT), "pages": page_no - 1, "counts": {v: len(selected[v]) for v in VERSIONS}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
