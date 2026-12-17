"""Извлечение текста из документов: PDF (текстовый слой → OCR), DOCX, XLSX, изображения, JSON/XML/TXT."""
import io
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
    if len(text) >= 40 * max(1, len(parts)) or not get_settings().ocr_enabled:
        return ExtractionResult(text, "text")
    # Скан: распознаём страницы
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(data)
        ocr_parts = []
        for i in range(min(len(doc), 30)):
            img = doc[i].render(scale=300 / 72).to_pil()
            ocr_parts.append(ocr_image(img))
        return ExtractionResult("\n".join(ocr_parts).strip(), "ocr")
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
