"""Извлечение текста из документов: PDF (текстовый слой → OCR), DOCX, XLSX, изображения, JSON/XML/TXT."""
import io
import re
import json
import logging
from pathlib import Path

from app.core.config import get_settings

log = logging.getLogger(__name__)


class ExtractionResult:
    def __init__(self, text: str, method: str, error: str | None = None, data=None):
        self.text, self.method, self.error, self.data = text, method, error, data


def ocr_image(img) -> str:
    import pytesseract

    return pytesseract.image_to_string(img, lang=get_settings().ocr_languages)


SHORT_WORDS = set("и в с к о у а я по на от до за из не но же ли бы во со об их ее её мы вы он г гг д т п ул va bu u i ва да ham".split())


def text_quality(t: str) -> float | None:
    """Доля «мусорных» слов в текстовом слое страницы (0 — чистый текст). None — текста слишком мало для оценки.
    Мусор: обрывки из 1–2 букв, смешение кириллицы и латиницы в слове, заглавная буква внутри слова
    («MACbY JTVIflTVI» — кириллица, сохранённая в PDF с неверной кодировкой шрифта)."""
    toks = re.findall(r"[^\W\d_]+", t or "")
    if len(toks) < 15:
        return None
    bad = 0
    for w in toks:
        if len(w) <= 2 and w.lower() not in SHORT_WORDS:
            bad += 1
        elif re.search(r"[a-zа-яё][A-ZА-ЯЁ]", w) or (re.search(r"[A-Za-z]", w) and re.search(r"[А-Яа-яЁё]", w)):
            bad += 1
    return bad / len(toks)


STAMP = re.compile(r"^\s*Документ\s+(?:подписан|отказан|отменен|отменён)\s*:", re.I)
GARBLED = 0.18  # выше — текстовый слой страницы сомнителен, страница распознаётся OCR


def _pdf(data: bytes) -> ExtractionResult:
    import pdfplumber

    parts = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                parts.append(page.extract_text(x_tolerance=1.5) or "")  # 1.5: не склеивать слова в тексте по ширине
    except Exception as e:  # повреждённый PDF
        return ExtractionResult("", "none", f"Не удалось прочитать PDF: {e}")
    text = "\n".join(parts).strip()
    if not get_settings().ocr_enabled:
        return ExtractionResult(text, "text")
    scan = len(text) < 40 * max(1, len(parts))
    # Страницы без текста или с испорченным текстовым слоем (часто — сканы с «наложенным» неверным текстом)
    # (штамп подписей Didox — таблица из коротких слов, его не перераспознаём)
    suspicious = [i for i, t in enumerate(parts)
                  if scan or len(t.strip()) < 40 or ((text_quality(t) or 0) > GARBLED and not STAMP.match(t))][:30]
    if not suspicious:
        return ExtractionResult(text, "text")
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(data)
        replaced = 0
        for i in suspicious:
            o = ocr_image(doc[i].render(scale=300 / 72).to_pil()).strip()
            q_old, q_new = text_quality(parts[i]), text_quality(o)
            if not o:
                continue
            # OCR заменяет текстовый слой, только если результат лучше: страница была пустой или мусора стало заметно меньше
            if len(parts[i].strip()) < 40 or q_old is None or (q_new is not None and q_new < q_old - 0.05):
                parts[i], replaced = o, replaced + 1
        out = "\n".join(parts).strip()
        if scan:
            return ExtractionResult(out, "ocr")
        return ExtractionResult(out, "text+ocr" if replaced else "text")
    except Exception as e:
        log.exception("OCR failed")
        return ExtractionResult(text, "text", f"OCR недоступен или завершился ошибкой: {e}")


def _docx(data: bytes) -> ExtractionResult:
    import docx

    d = docx.Document(io.BytesIO(data))
    lines = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            lines.append(" | ".join(c.text.strip() for c in row.cells))
    return ExtractionResult("\n".join(lines).strip(), "docx")


def read_table(data: bytes, filename: str) -> list[list]:
    """Строки таблицы из XLSX/XLS/CSV."""
    ext = Path(filename).suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if ext == ".csv" or ext == ".txt":
        import csv

        text = data.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
        return [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    if ext == ".xls":
        try:
            import xlrd  # необязательная зависимость
        except ImportError as e:
            raise ValueError("Формат .xls: сохраните файл как .xlsx или установите xlrd") from e
        b = xlrd.open_workbook(file_contents=data)
        sh = b.sheet_by_index(0)
        return [sh.row_values(i) for i in range(sh.nrows)]
    raise ValueError(f"Неподдерживаемый табличный формат: {ext}")


def extract(data: bytes, filename: str) -> ExtractionResult:
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf(data)
        if ext == ".docx":
            return _docx(data)
        if ext in (".xlsx", ".xlsm", ".xls", ".csv"):
            rows = read_table(data, filename)
            text = "\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows)
            return ExtractionResult(text, "xlsx", data=rows)
        if ext == ".json":
            obj = json.loads(data.decode("utf-8-sig"))
            return ExtractionResult(json.dumps(obj, ensure_ascii=False, indent=1), "json", data=obj)
        if ext in (".txt", ".xml", ".html", ".htm"):
            return ExtractionResult(data.decode("utf-8-sig", errors="replace"), "text")
        if ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"):
            if not get_settings().ocr_enabled:
                return ExtractionResult("", "none", "OCR отключён")
            from PIL import Image

            return ExtractionResult(ocr_image(Image.open(io.BytesIO(data))).strip(), "ocr")
        if ext == ".doc":
            return ExtractionResult("", "none", "Формат .doc не поддерживается: сохраните документ как .docx или PDF")
    except Exception as e:
        log.exception("extraction failed")
        return ExtractionResult("", "none", f"Ошибка извлечения текста: {e}")
    return ExtractionResult("", "none", f"Формат {ext or 'без расширения'} не поддерживается для извлечения текста")


def pdf_first_page_text(data: bytes) -> str:
    """Текстовый слой первой страницы (штамп подписей Didox) без OCR."""
    import pdfplumber

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return (pdf.pages[0].extract_text(x_tolerance=1.5) or "") if pdf.pages else ""
    except Exception:
        return ""


def extract_tables(data: bytes, filename: str) -> list[dict]:
    """Таблицы документа с восстановленными ячейками: [{"page": N, "rows": [[ячейка, ...], ...]}]. PDF — по линиям таблицы
    (pdfplumber), DOCX — таблицы документа. Сканы без текстового слоя таблиц не дают."""
    name = (filename or "").lower()
    out: list[dict] = []
    try:
        if name.endswith(".pdf") or data[:4] == b"%PDF":
            import pdfplumber

            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for i, page in enumerate(pdf.pages[:60], 1):
                    for t in page.extract_tables():
                        out.append({"page": i, "rows": [[re.sub(r"\s+", " ", c or "").strip() for c in r] for r in t]})
        elif name.endswith(".docx"):
            import docx

            d = docx.Document(io.BytesIO(data))
            for t in d.tables:
                out.append({"page": None, "rows": [[c.text.strip() for c in r.cells] for r in t.rows]})
    except Exception:
        log.exception("table extraction failed")
    return out
