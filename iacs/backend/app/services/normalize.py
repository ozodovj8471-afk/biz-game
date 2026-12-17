"""Детерминированные нормализаторы: ИНН, суммы, даты, номера документов, наименования."""
import re
from datetime import date, datetime

MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
    "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
    # узбекский (латиница)
    "yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6, "iyul": 7, "avgust": 8,
    "sentyabr": 9, "oktyabr": 10, "noyabr": 11, "dekabr": 12,
}


def digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def norm_inn(s) -> str | None:
    """ИНН юрлица РУз — 9 цифр; ПИНФЛ физлица — 14 цифр."""
    d = digits(s)
    return d if len(d) in (9, 14) else None


def inn_kind(inn: str | None) -> str | None:
    if not inn:
        return None
    return {9: "ИНН", 14: "ПИНФЛ"}.get(len(inn))


def to_number(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u00a0", " ").replace(" ", "").replace("'", "")
    s = re.sub(r"(сум|сўм|so'm|uzs|usd|eur|rub)\.?$", "", s, flags=re.I)
    if s.count(",") and s.count("."):
        # 1.234.567,89 или 1,234,567.89
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif s.count(",") == 1 and len(s.split(",")[1]) <= 2:
        s = s.replace(",", ".")
    elif s.count(",") >= 1:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def money(v) -> float:
    return round(float(v or 0) + 0.0, 2)


def to_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip().lower().replace("«", "").replace("»", "").replace('"', "")
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", s)
    if m:
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        return _mk(y, int(m[2]), int(m[1]))
    m = re.search(r"(\d{1,2})\s*-?\s*([a-zа-яё']+)\s+(\d{4})", s)
    if m:
        mon = month_from_word(m[2])
        if mon:
            return _mk(int(m[3]), mon, int(m[1]))
    m = re.search(r"(\d{4})\s*-?\s*(?:yil)?\s*(\d{1,2})\s*-?\s*([a-z']+)", s)  # 2025 yil 12 mart
    if m:
        mon = month_from_word(m[3])
        if mon:
            return _mk(int(m[1]), mon, int(m[2]))
    return None


def month_from_word(w: str) -> int | None:
    w = w.lower()
    for k in sorted(MONTHS, key=len, reverse=True):
        if w.startswith(k):
            return MONTHS[k]
    return None


def _mk(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def norm_docnum(s) -> str:
    """Номер документа для сравнения: без №, пробелов, регистра, ведущих нулей в числовых частях."""
    t = str(s or "").lower().strip()
    t = re.sub(r"^(договор|контракт|shartnoma|эсф|счет-фактура|счёт-фактура|акт|№|n|no)\s*", "", t)
    t = t.replace("№", "").replace(" ", "")
    t = t.translate(str.maketrans("авекмнорстху", "abekmhopctxy"))  # кириллица, похожая на латиницу
    t = re.sub(r"\d+", lambda m: str(int(m.group())), t)
    return t.strip("-_/.")


STOP_WORDS = {"и", "в", "на", "по", "с", "для", "за", "от", "к", "о", "об", "услуги", "услуг", "оказание",
              "оказанию", "поставка", "работы", "работ", "товар", "товары", "договор", "согласно", "период",
              "месяц", "год", "the", "of", "a", "xizmat", "xizmatlari", "ko'rsatish", "uchun", "ooo", "ооо"}


def tokens(s) -> set[str]:
    words = re.findall(r"[a-zа-яёўқғҳ']{3,}", str(s or "").lower())
    out = set()
    for w in words:
        if w in STOP_WORDS:
            continue
        out.add(w[:6])  # грубый стемминг: первые 6 букв
    return out


def name_key(s) -> str:
    """Ключ наименования организации: без ОПФ, кавычек и регистра."""
    t = str(s or "").lower()
    t = re.sub(r"\b(ооо|оао|ао|чп|ип|сп|xk|mchj|qk|ooo|llc|ltd|ип|частное предприятие|общество с ограниченной ответственностью)\b", " ", t)
    t = re.sub(r"[\"'«»“”.,]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_RU_NUM = {
    "ноль": 0, "один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
    "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
    "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20,
    "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
    "сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500, "шестьсот": 600, "семьсот": 700,
    "восемьсот": 800, "девятьсот": 900,
}
_RU_SCALE = (("миллиард", 10**9), ("миллион", 10**6), ("тысяч", 10**3))


def ru_words_to_int(text: str) -> int | None:
    """Целое число, записанное прописью по-русски в именительном падеже («Семнадцать миллионов девятьсот двадцать шесть
    тысяч пятьсот»). Если встречается незнакомое слово (другой падеж, узбекский текст) — None: сверка не выполняется."""
    words = re.findall(r"[а-яё]+", (text or "").lower())
    if not words:
        return None
    total = group = 0
    for w in words:
        if w in _RU_NUM:
            group += _RU_NUM[w]
            continue
        scale = next((v for k, v in _RU_SCALE if w.startswith(k)), None)
        if scale is None:
            return None
        total += (group or 1) * scale
        group = 0
    return total + group
