"""Цены из договора и спецификаций: таблицы «наименование — ед. — кол-во — цена — сумма».

Источники: таблицы документа (ячейки восстанавливаются по линиям таблицы) и строки текста, у которых
количество × цена = сумма (проверка арифметикой исключает случайные совпадения чисел). Результат — предложение:
спецификация в системе создаётся только по действию бухгалтера.
"""
import re

from app.services.normalize import to_number

UNITS = {"шт", "шт.", "штук", "dona", "кг", "kg", "г", "л", "литр", "м", "м2", "м²", "кв.м", "кв.м.", "м3", "т", "тонна", "тн",
         "упак", "упак.", "уп", "уп.", "компл", "компл.", "к-т", "пачка", "рулон", "лист", "услуга", "усл", "усл.", "мес",
         "месяц", "час", "ч", "день", "сутки", "рейс", "код", "лиц", "лицензия", "пог.м", "п.м", "сум"}
SKIP_NAME = re.compile(r"^\s*(?:итого|всего|в\s+том\s+числе|ндс\b|jami)", re.I)


def _key(h: str) -> str:
    return re.sub(r"[\s\-]+", "", (h or "").lower())


def _columns(header: list[str]) -> dict:
    cols: dict = {}
    for i, h in enumerate(header):
        k = _key(h)
        if not k:
            continue
        if "ставк" in k and "ндс" in k:
            cols.setdefault("vat_rate", i)
        elif re.search(r"суммандс|ндс,?сум|^ндс", k) and "сндс" not in k and "включая" not in k:
            cols.setdefault("vat_amount", i)
        elif re.search(r"цена|вознагр|тариф|заед", k):
            cols.setdefault("price", i)
        elif k.startswith("кол") or "количеств" in k and "возможн" not in k:
            cols.setdefault("quantity", i)
        elif k.startswith("ед") or "единицаизм" in k or "ед.изм" in k:
            cols.setdefault("unit", i)
        elif re.search(r"сумма|стоимость|итог", k):
            cols.setdefault("amount", i)
        elif re.search(r"наименован|вид|товар|услуг|работ|продукц|nomi", k):
            cols.setdefault("name", i)
    if "price" not in cols and "amount" in cols and "quantity" not in cols:
        cols["price"] = cols.pop("amount")  # «№ — Наименование — Стоимость»: тариф за единицу
    return cols


def _vat_flag(header: list[str], cols: dict) -> bool | None:
    txt = " ".join(_key(header[i]) for i in (cols.get("price"), cols.get("amount")) if i is not None)
    if re.search(r"сндс|включаяндс|втомчислендс|сучетомндс|сучётомндс", txt):
        return True
    if re.search(r"безндс|безучетандс", txt):
        return False
    return None


def _num(cell: str) -> float | None:
    m = re.match(r"\s*(\d[\d\s\u00a0'.,]*)", cell or "")
    return to_number(m.group(1).strip()) if m else None


def from_tables(tables: list[dict]) -> list[dict]:
    """Список найденных таблиц цен: [{"page", "prices_include_vat", "items": [...]}]."""
    found = []
    for t in tables:
        rows = [r for r in t["rows"] if any(c for c in r)]
        if len(rows) < 2:
            continue
        # заголовок может занимать 1–2 строки (объединённые ячейки)
        for hlen in (1, 2):
            header = [" ".join(r[i] if i < len(r) else "" for r in rows[:hlen]) for i in range(max(len(r) for r in rows[:hlen]))]
            cols = _columns(header)
            if "name" in cols and "price" in cols:
                break
        else:
            continue
        if hlen == 1 and len(rows) > 2 and not any(re.search(r"\d", c or "") for c in rows[1]):
            # вторая строка без цифр — продолжение заголовка («Цена без» / «НДС»)
            hlen, header = 2, [" ".join(r[i] if i < len(r) else "" for r in rows[:2]) for i in range(max(len(r) for r in rows[:2]))]
            cols = _columns(header) if {"name", "price"} <= _columns(header).keys() else cols
        vat = _vat_flag(header, cols)
        items = []
        for r in rows[hlen:]:
            cell = lambda f: r[cols[f]] if f in cols and cols[f] < len(r) else ""  # noqa: E731
            name = re.sub(r"\s+", " ", cell("name")).strip()
            if not name or SKIP_NAME.match(name) or re.fullmatch(r"[\d.]+", name):
                continue
            price, qty, amount = _num(cell("price")), _num(cell("quantity")), _num(cell("amount"))
            if price is None and amount is None:
                continue
            unit = cell("unit").strip() or None
            if unit and re.fullmatch(r"(?i)сум|сўм|so'm|uzs|руб|usd|\$", unit):
                unit = None  # в колонке «Ед.» указана валюта, а не единица измерения
            if not unit and re.search(r"/\s*мес", cell("price"), re.I):
                unit = "месяц"
            if price is None and qty and amount is not None:
                price = round(amount / qty, 2)
            items.append({"name": name[:500], "unit": (unit or None) and unit[:50], "quantity": qty, "price": price,
                          "amount": amount if amount is not None else (round(qty * price, 2) if qty and price else None),
                          "vat_rate": _num(cell("vat_rate"))})
        if items:
            found.append({"page": t.get("page"), "prices_include_vat": vat, "items": items, "source": "таблица"})
    return found


NUM_CHUNK = re.compile(r"^\d{1,3}(?:[.,]\d{1,2})?$|^\d+(?:[.,]\d{1,2})?$")


def _segmentations(chunks: list[str]):
    """Разбиения хвоста строки «6 000 838,60 5 031 600,00» на числа: пробел — и разделитель тысяч, и разделитель колонок."""
    if not chunks:
        yield []
        return
    for k in range(1, min(len(chunks), 5) + 1):
        head = chunks[:k]
        if any(re.search(r"[.,]", c) for c in head[:-1]):
            break  # дробная часть только в последней группе числа
        if k > 1 and (len(head[0]) > 3 or any(not re.fullmatch(r"\d{3}(?:[.,]\d{1,2})?", c) for c in head[1:])):
            continue
        v = to_number(" ".join(head))
        if v is None:
            continue
        for rest in _segmentations(chunks[k:]):
            yield [v] + rest


def from_text(text: str, tol: float = 1.0) -> list[dict]:
    """Строки «[№] Наименование [ед.] кол-во цена сумма»: принимаются, только если кол-во × цена = сумма."""
    items = []
    for line in (text or "").splitlines():
        toks = line.split()
        tail = []
        while toks and NUM_CHUNK.match(toks[-1]):
            tail.insert(0, toks.pop())
        if len(tail) < 3 or not toks:
            continue
        unit = toks.pop() if toks and toks[-1].lower() in UNITS else None
        if toks and re.fullmatch(r"\d{1,3}\.?", toks[0]):
            toks = toks[1:]
        name = " ".join(toks).strip()
        if len(name) < 3 or SKIP_NAME.match(name) or not re.search(r"[^\W\d_]{3,}", name):
            continue
        for nums in _segmentations(tail):
            if len(nums) != 3:  # кол-во, цена, сумма — вся числовая часть строки
                continue
            qty, price, amount = nums[0], nums[1], nums[2]
            if qty and price and abs(qty * price - amount) <= max(tol, amount * 0.0005):
                items.append({"name": name[:500], "unit": unit, "quantity": qty, "price": price, "amount": amount, "vat_rate": None})
                break
    return [{"page": None, "prices_include_vat": None, "items": items, "source": "текст"}] if items else []


def find_prices(text: str, tables: list[dict] | None = None) -> dict | None:
    """Цены документа: сначала таблицы, затем строки текста. {"prices_include_vat", "items", "sources"}."""
    groups = from_tables(tables or []) or from_text(text)
    if not groups:
        return None
    items, seen = [], set()
    for g in groups:
        for it in g["items"]:
            k = (it["name"].lower(), it["price"], it["quantity"])
            if k not in seen:
                seen.add(k)
                items.append(it)
    flags = {g["prices_include_vat"] for g in groups} - {None}
    if flags == {True} or flags == {False}:
        vat = flags.pop()
    else:
        vat = None
    if vat is None and re.search(r"цен\w*[^.]{0,60}(?:включа\w*|с учетом|с учётом)\s+ндс", (text or "").lower()):
        vat = True
    src = "; ".join(f"{g['source']}" + (f", стр. {g['page']}" if g.get("page") else "") for g in groups)
    return {"prices_include_vat": vat, "items": items, "sources": src}
