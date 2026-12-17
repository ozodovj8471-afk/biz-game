"""Правила извлечения данных из текста документов.

Каждое извлечённое значение сопровождается «доказательством» — номером пункта и фрагментом текста,
чтобы бухгалтер видел, откуда взято значение. Результат — всегда предложение: в карточку документа
данные попадают только после подтверждения пользователем.
"""
import re
from datetime import date

from app.services.normalize import digits, norm_inn, ru_words_to_int, to_date, to_number

NUM = r"(\d{1,3}(?:[ \u00a0'.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
DATE_RX = r"(\d{1,2}[./]\d{1,2}[./]\d{2,4}|[«\"]?\d{1,2}[»\"]?\s+[а-яё]+\s+\d{4}|\d{4}-\d{2}-\d{2})"
CUR_RX = r"(сум|сўм|so'm|uzs|долл|usd|\$|евро|eur|€|руб|rub)"

CLAUSE_CATEGORIES = [
    ("subject", ["предмет", "predmet", "shartnoma predmeti"]),
    ("price", ["цена", "стоимость", "сумма договора", "summa", "narx"]),
    ("payment", ["оплат", "оплач", "расчет", "расчёт", "to'lov", "платеж", "платёж"]),
    ("delivery", ["поставк", "отгрузк", "доставк", "yetkazib"]),
    ("acceptance", ["при[её]мк", "сдачи", "при[её]ма", r"\bакт(?:а|ом|у|ы|е|ов|ами|ах)?\b", "qabul"]),
    ("obligations", ["обязанност", "права и обязанност", "majburiyat"]),
    ("liability", ["ответственност", "штраф", "неустойк", r"\bпен[иеюя]", "javobgarlik"]),
    ("force_majeure", ["форс", "непреодолим"]),
    ("disputes", ["спор", "арбитраж", "низо"]),
    ("termination", ["расторжен", "расторгн", "bekor qilish"]),
    ("term", ["срок действия", "действия договора", "срок аренды", "срок субаренды", "amal qilish", "прекращен"]),
    ("confidentiality", ["конфиденциальн", "maxfiy"]),
    ("personal_data", ["персональн"]),
    ("ethics", ["корпоративной этики", "антикоррупц"]),
    ("interaction", ["порядок взаимодействия", "взаимодействие сторон"]),
    ("requisites", ["реквизит", "адреса", "rekvizit"]),
    ("other", ["прочие", "заключительн", "особые"]),
]

# Из каких разделов подпункт может быть отнесён к категории по собственному тексту (например, приёмка внутри раздела «Стоимость»)
OWN_PARENTS = {
    "payment": {"price", "other", "obligations", "subject"},
    "acceptance": {"price", "payment", "obligations", "other", "delivery", "subject"},
    "delivery": {"obligations", "other", "subject", "price"},
    "termination": {"term", "other"},
    "liability": {"other", "obligations"},
}

ORDINAL_DAYS = {"первого": 1, "второго": 2, "третьего": 3, "четвертого": 4, "четвёртого": 4, "пятого": 5, "шестого": 6,
                "седьмого": 7, "восьмого": 8, "девятого": 9, "десятого": 10, "пятнадцатого": 15, "двадцатого": 20,
                "двадцать пятого": 25, "тридцатого": 30}

CLAUSE_START = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(.+)$")


DOC_KIND_TITLES = {
    "contract": "договор", "supplement": "доп. соглашение", "specification": "спецификация", "invoice": "счёт-фактура (ЭСФ)",
    "act_services": "акт оказанных услуг / отчёт об оказании услуг", "act_works": "акт выполненных работ",
    "waybill": "накладная", "acceptance_act": "акт приёма-передачи", "payment": "платёжное поручение",
    "bill": "счёт на оплату (не счёт-фактура)", "letter": "письмо / уведомление", "reconciliation": "акт сверки",
    "reimbursement": "акт (счёт) на возмещение расходов", "unknown": "тип не определён",
}

STAMP_START = re.compile(r"^\s*Документ\s+(?:подписан|отказан|отменен|отменён|отозван|аннулирован)\s*:", re.I)
STAMP_EVENT = re.compile(r"Документ\s+(подписан|отказан|отменен|отменён|отозван|аннулирован)\s*:", re.I)


def split_didox_stamp(text: str) -> tuple[str | None, str]:
    """Didox печатает первой страницей «штамп» подписей (кто, когда, статус) и протокол подписания.
    Возвращает (штамп, текст документа без штампа); если штампа нет — (None, text)."""
    if not text or not STAMP_START.match(text):
        return None, text or ""
    lines = text.splitlines()
    for i, line in enumerate(lines[:120]):
        if re.match(r"^\s*Номер и дата\b", line, re.I):
            end = i + 1
            if end < len(lines) and re.match(r"^\s*По\s+\S+.*№", lines[end]):
                end += 1
            return "\n".join(lines[:end]), "\n".join(lines[end:])
    return None, text


def didox_stamp(text: str) -> dict | None:
    """Сведения штампа Didox: события (подписан / отказан / отменён) и ИНН (ПИНФЛ) подписантов.
    Это отметка в печатной форме документа, а не проверка ЭЦП: подпись криптографически не проверяется."""
    stamp, _ = split_didox_stamp(text)
    if not stamp:
        return None
    events = [e.lower().replace("ё", "е") for e in STAMP_EVENT.findall(stamp)]
    inns = list(dict.fromkeys(re.findall(r"(?:ИНН|ПИНФЛ)\s*:\s*(\d{14}|\d{9})\b", stamp)))
    return {"events": events, "signer_inns": inns, "refused": "отказан" in events,
            "cancelled": any(e in ("отменен", "отозван", "аннулирован") for e in events)}


# «АКТ», «АКТ № 41», «АКТ № 41 от 30.11.2026 г.» перед видом акта («оказанных услуг», «выполненных работ»)
ACT_HEAD = r"акт(?:\s*(?:№|n)\s*[\w\-/]+)?(?:\s+от\s+[\d.]+(?:\s*г(?:ода)?\.?)?)?\s+"
TITLE_RULES = [  # по заголовку документа (начало строки)
    ("invoice", r"сч[её]т[\s-]*фактур|hisob[\s-]*faktura"),
    ("bill", r"сч[её]т\b|hisob\b"),
    ("reconciliation", r"акт\s+сверки|solishtirma"),
    ("reimbursement", r"акт\s+на\s+возмещени|возмещени"),
    ("act_services", ACT_HEAD + r"(?:при[её]ма[-\s]+сдачи\s+)?(?:об\s+)?оказан|отч[её]т\b.{0,40}оказан|xizmatlar\s+ko'rsatilganligi"),
    ("act_works", ACT_HEAD + r"(?:при[её]м(?:ки|а[-\s]+сдачи)\s+)?выполненных|bajarilgan\s+ishlar"),
    ("acceptance_act", r"акт\s+при[её]ма"),
    ("supplement", r"дополнительное\s+соглашение|доп\.?\s*соглашение|qo'shimcha\s+kelishuv"),
    ("specification", r"спецификаци|spetsifikatsiya"),
    ("waybill", r"(?:товарно-транспортная\s+)?накладная|yuk\s+xati"),
    ("payment", r"плат[её]жное\s+поручение|to'lov\s+topshiriqnomasi"),
    ("letter", r"уведомлени|извещени|письмо|уважаем|руководителю|xat\b|bildirishnoma"),
    ("contract", r"договор\b|договор\s+(?:№|n)|контракт\b|shartnoma\b"),
]


def _title_kind(body: str) -> str | None:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()][:8]
    for i, line in enumerate(lines):
        m = re.match(r"^((?:\w ){3,}\w)\b", line)  # «Д О Г О В О Р № 4»
        if m:
            line = m.group(1).replace(" ", "") + line[m.end():]
        both = (line + " " + (lines[i + 1] if i + 1 < len(lines) else "")).lower()
        for kind, rx in TITLE_RULES:
            if re.match(rx, both):
                return kind
    return None


def classify(text: str, filename: str = "") -> str:
    _, body = split_didox_stamp(text or "")
    kind = _title_kind(body)
    if kind:
        return kind
    t = (filename + " " + body[:3000]).lower()
    rules = [
        ("supplement", ["дополнительное соглашение", "доп. соглашение", "допсоглашение", "qo'shimcha kelishuv",
                        "дополнительное соглашение №"]),
        ("specification", ["спецификация", "spetsifikatsiya", "приложение № 1 к договору"]),
        ("invoice", ["счет-фактура", "счёт-фактура", "hisob-faktura", "facturano", "facturaid", "\"products\""]),
        ("act_services", ["акт оказанных услуг", "акт об оказании услуг", "xizmatlar ko'rsatilganligi"]),
        ("act_works", ["акт выполненных работ", "акт приемки выполненных работ", "bajarilgan ishlar"]),
        ("waybill", ["накладная", "товарно-транспортная", "yuk xati"]),
        ("acceptance_act", ["акт приема-передачи", "акт приёма-передачи"]),
        ("payment", ["платежное поручение", "платёжное поручение", "to'lov topshiriqnomasi"]),
        ("contract", ["договор", "контракт", "shartnoma"]),
    ]
    head = t[:600]
    for kind, words in rules:  # сначала по началу документа
        if any(w in head for w in words):
            return kind
    for kind, words in rules:
        if any(w in t for w in words):
            return kind
    return "unknown"


# ------------------------------------------------------------------ пункты договора


def split_clauses(text: str) -> list[dict]:
    """Разбивает текст на пункты по нумерации «1.», «2.3.», «4.1.2». Раздел наследует категорию заголовка;
    у каждого пункта есть и собственная категория по его тексту («own»)."""
    clauses: list[dict] = []
    appendix = False
    top_dotted = None  # стиль нумерации разделов документа: «1.» или «1»
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"\d{1,14}", line):  # номера страниц и штрих-коды колонтитулов
            continue
        if clauses and re.match(r"^приложение\s*(?:№|n)?\s*\d+\s*$|^приложение\s*(?:№|n)\s*\d+\b.{0,60}к\s+договор", line, re.I) \
                and any(c["number"] for c in clauses):
            appendix = True  # приложения (акты, правила) со своей нумерацией — не смешиваются с пунктами договора
        m = CLAUSE_START.match(line)
        if m and "." not in m.group(1):
            dotted = bool(re.match(r"^\s*\d{1,2}\.", line))
            if top_dotted is None:
                top_dotted = dotted
            elif top_dotted and not dotted:
                m = None  # разделы «2.», а строка «1 Этикетки шт 6 000 …» — строка таблицы внутри пункта
        if m and clauses and clauses[-1]["text"] and re.search(r"(?:\bп|\bпп|\bпункт\w*|\bраздел\w*|\bстать\w*|\bсм)\.?\s*$",
                                                             clauses[-1]["text"], re.I) and m.group(2)[:1].islower():
            m = None  # перенос строки внутри ссылки: «…указанных в п.» / «1.1 настоящего Договора, …»
        if m and not re.match(r"^\d{1,2}\.\d{1,2}\.\d{2,4}", line):  # не дата
            number, rest = m.group(1), m.group(2)
            is_section = "." not in number and (rest.isupper() or len(rest) < 70)
            clauses.append({"number": number, "text": rest, "is_section": is_section, "appendix": appendix})
        elif clauses:
            clauses[-1]["text"] += " " + line
        else:
            clauses.append({"number": None, "text": line, "is_section": False, "appendix": appendix})
    section_cat, section_title = "other", None
    out: list[dict] = []
    for c in clauses:
        if c["number"] is None:
            if out and out[-1]["number"] is None:
                out[-1]["text"] += " " + c["text"]
            else:
                out.append({"number": None, "title": "Преамбула", "text": c["text"], "category": "preamble", "own": "preamble"})
            continue
        own = categorize(c["text"][:250])
        if c["is_section"]:
            section_cat, section_title = categorize(c["text"][:120]), c["text"].strip()[:200]
            out.append({"number": c["number"], "title": section_title, "text": c["text"], "category": section_cat, "own": section_cat,
                        "section": section_cat, "appendix": c["appendix"]})
            continue
        category = own if (section_cat in ("price", "other") and own == "payment") else (section_cat if section_cat != "other" else own)
        out.append({"number": c["number"], "title": section_title, "text": c["text"], "category": category, "own": own,
                    "section": section_cat, "appendix": c["appendix"]})
    return out


def categorize(s: str, default: str = "other") -> str:
    t = s.lower()
    for cat, words in CLAUSE_CATEGORIES:
        if any(re.search(w, t) for w in words):
            return cat
    return default


# в разделе «Предмет» «принять и оплатить» — общая формула; условием оплаты подпункт считается при наличии конкретики
PAYMENT_SPECIFICS = re.compile(r"в\s+течени[еи]|не\s+позднее|предоплат|предварительн\w*\s+оплат|аванс|\d\s*%|расч[её]тн\w*\s+сч[её]т"
                               r"|ежемесячн|числа\s+(?:текущего|следующего|каждого)|по\s+факту|в\s+порядке", re.I)


def clauses_of(clauses: list[dict], cat: str) -> list[dict]:
    """Пункты категории из раздела договора этой категории; если такого раздела нет — подпункты других разделов,
    чей собственный текст относится к категории (приёмка в разделе «Стоимость» и т.п.). Вложенные подпункты
    добавляются (8.2 → 8.2.1). Приложения со своей нумерацией не учитываются."""
    main = [c for c in clauses if c["number"] and "." in c["number"] and not c.get("appendix")]
    sel = [c for c in main if c.get("section") == cat] or [c for c in main if c["category"] == cat]
    if not sel:
        sel = [c for c in main if c.get("own") == cat and c["category"] in OWN_PARENTS.get(cat, set())
               and not (cat == "payment" and c["category"] == "subject" and not PAYMENT_SPECIFICS.search(c["text"]))]
    nums = {c["number"] for c in sel}
    for c in main:
        if c["number"] not in nums and any(c["number"].startswith(n + ".") for n in nums):
            sel.append(c)
            nums.add(c["number"])
    order = {id(c): i for i, c in enumerate(clauses)}
    return sorted(sel, key=lambda c: order[id(c)])


def _find(clauses: list[dict], pattern: str, cats: tuple[str, ...] | None = None, flags=re.I):
    rx = re.compile(pattern, flags)
    ordered = sorted(clauses, key=lambda c: (1 if c.get("appendix") else 0, 0 if cats and c["category"] in cats else 1))
    for c in ordered:
        m = rx.search(c["text"])
        if m:
            return m, c
    return None, None


def _ev(c: dict | None, m) -> dict | None:
    if not c:
        return None
    s = c["text"]
    start = max(0, m.start() - 60) if m else 0
    return {"clause": c["number"] or c.get("title") or "преамбула",
            "text": s[start: (m.end() + 80) if m else 200].strip()}


SELLER_WORDS = ("исполнител", "поставщик", "продав", "подрядчик", "арендодател", "субарендодател", "лизингодател", "ссудодател",
                "лицензиар",
                "bajaruvchi", "yetkazib beruvchi", "sotuvchi", "ijaraga beruvchi")
BUYER_WORDS = ("заказчик", "покупател", "арендатор", "субарендатор", "лизингополучател", "ссудополучател", "лицензиат",
               "пользовател",
               "buyurtmachi", "xaridor", "ijarachi")


# только как прямое наименование стороны («именуемое в дальнейшем «Банк»»): рядом с ИНН слово «банк» — это реквизиты
NAMED_SELLER_WORDS = ("банк",)


def _role_near(text: str, start: int, end: int) -> str | None:
    after = text[end: end + 160].lower()
    m = re.search(r"именуем\w*\s+в\s+дальнейшем\s+[«\"]?(\w+)", after)
    if m:
        w = m.group(1)
        if w.startswith(SELLER_WORDS):
            return "seller"
        if w.startswith(BUYER_WORDS):
            return "buyer"
    before = text[max(0, start - 200): start].lower()
    pos = {w: before.rfind(w) for w in SELLER_WORDS + BUYER_WORDS}
    w, p = max(pos.items(), key=lambda kv: kv[1])
    if p < 0:
        return None
    return "seller" if w in SELLER_WORDS else "buyer"


def find_inns(text: str) -> list[dict]:
    """ИНН/ПИНФЛ в тексте с ролью стороны. Роль берётся по первому вхождению, где она определяется;
    если у всех найденных ИНН получилась одна и та же роль (реквизиты в две колонки) — роль считается неизвестной."""
    out: dict[str, dict] = {}
    for m in re.finditer(r"(?:инн|stir|tin|пинфл|жшшир)\s*[:№]?\s*(\d[\d ]{7,16}\d)", text or "", re.I):
        inn = norm_inn(m.group(1))
        if not inn:
            continue
        x = out.setdefault(inn, {"inn": inn, "role": None})
        if x["role"] is None:
            x["role"] = _role_near(text, m.start(), m.end())
    res = list(out.values())
    roles = {x["role"] for x in res if x["role"]}
    if len(res) > 1 and len(roles) == 1 and all(x["role"] for x in res):
        for x in res:
            x["role"] = None
    return res


def _name_core(name: str | None) -> str | None:
    """«ООО "Alfa Servis"» → «alfa servis» (без организационно-правовой формы и кавычек)."""
    t = re.sub(r"[«»\"'“”„`]", " ", (name or "").lower())
    t = re.sub(r"\b(ооо|ип|ао|ак|чп|оао|зао|ук|mchj|xk|aj|chp|qk|llc|ltd|ип ооо|ип ооо)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) >= 3 else None


def role_by_name(text: str, name: str | None) -> str | None:
    """Роль организации по её наименованию в преамбуле договора: «Исполнитель ООО «Alfa Servis»…»
    или «ООО «…», именуемое в дальнейшем «Покупатель»»."""
    core = _name_core(name)
    if not core:
        return None
    low = (text or "").lower()
    rx = re.compile(r"\s+".join(re.escape(w) for w in core.split()))
    for m in rx.finditer(low):
        after = low[m.end(): m.end() + 160]
        mm = re.search(r"именуем\w*\s+в\s+дальнейшем\s+[«\"]?(\w+)", after)
        if mm:
            w = mm.group(1)
            if w.startswith(SELLER_WORDS + NAMED_SELLER_WORDS):
                return "seller"
            if w.startswith(BUYER_WORDS):
                return "buyer"
        before = low[max(0, m.start() - 40): m.start()]
        found = [(before.rfind(w), "seller") for w in SELLER_WORDS] + [(before.rfind(w), "buyer") for w in BUYER_WORDS]
        pos, role = max(found)
        if pos >= 0:
            return role
    return None


ORG_FORM = r"(?:ООО|ОАО|ЗАО|АО|ЧП|ИП|СП|ЧУП|ГУП|ДП|ТОО|МЧЖ|MChJ|MCHJ|AJ|XK|YaTT|ЯТТ|OOO|LLC)"
PARTY_NAME = ORG_FORM + r"(?:\s+" + ORG_FORM + r")?\s*[«\"„“][^»\"”\n]{2,80}[»\"”](?:[»\"”])?"


def party_names(text: str) -> dict:
    """Наименования сторон из преамбулы: {"seller": "ООО «…»", "buyer": "…"} по формулам
    «ООО «X», именуемое в дальнейшем «Поставщик»» и «Исполнитель ООО «X»»."""
    pre = (text or "")[:2500]
    out: dict = {}

    def role_of(word: str):
        w = word.lower()
        return "seller" if w.startswith(SELLER_WORDS + NAMED_SELLER_WORDS) else "buyer" if w.startswith(BUYER_WORDS) else None

    for m in re.finditer("(" + PARTY_NAME + r")[^.;]{0,250}?именуем\w*\s+в\s+дальнейшем\s+[«\"]?(\w+)", pre):
        r = role_of(m.group(2))
        if r and r not in out:
            out[r] = re.sub(r"\s+", " ", m.group(1)).strip()
    for m in re.finditer(r"(?im)^\s*(\w+)\s+(" + PARTY_NAME + ")", pre):
        r = role_of(m.group(1))
        if r and r not in out:
            out[r] = re.sub(r"\s+", " ", m.group(2)).strip()
    return out


def find_accounts(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"(?<!\d)(\d{20})(?!\d)", (text or "").replace(" ", ""))))


def fmt_num(v) -> str:
    s = f"{v:,.2f}".replace(",", " ")
    return s[:-3] if s.endswith(".00") else s.replace(".", ",")


def amount_words_mismatches(clauses: list[dict]) -> list[dict]:
    """Суммы, у которых число цифрами не совпадает с числом прописью: «21 030 000,00 (Семнадцать миллионов …) сумов».
    Сравнивается целая часть; если пропись не в именительном падеже или не по-русски — сверка не выполняется."""
    out = []
    for c in clauses:
        for m in re.finditer(NUM + r"\s*\(([^()]{3,200})\)", c["text"]):
            num = to_number(m.group(1))
            words = ru_words_to_int(m.group(2))
            if num is None or words is None or num < 1000:
                continue
            if int(num) != words:
                out.append({"clause": c["number"], "number": num, "words": m.group(2).strip(), "words_value": words,
                            "text": f"П. {c['number']}: сумма цифрами {fmt_num(num)} не совпадает с суммой прописью "
                                    f"«{m.group(2).strip()}» ({fmt_num(words)})"})
    return out


def parse_contract(text: str, own_inn: str | None = None, own_name: str | None = None, own_aliases: list | None = None,
                   counterparty_name: str | None = None) -> dict:
    """own_aliases — другие наименования организации (например, из Didox: «... MCHJ»); counterparty_name — наименование
    контрагента: если роль организации по её наименованию не найдена, она противоположна роли контрагента."""
    clauses = split_clauses(text)
    flat = (text or "")[:6000]
    # заголовок вразрядку: «Д О Г О В О Р № 4» → «ДОГОВОР № 4»
    flat = re.sub(r"(?m)^(\s*)((?:[^\W\d_] ){3,}[^\W\d_])\b", lambda m: m.group(1) + m.group(2).replace(" ", ""), flat)
    res: dict = {"evidence": {}, "warnings": []}
    ev = res["evidence"]

    # Номер и дата: «Договор № N от ДАТА», протокол подписания Didox («По договору № N от ДАТА»), «Дата подписания: ДАТА»
    num_rx = r"(?:договор|контракт|shartnoma)[а-я]*(?:\s+[а-яё]+){0,3}?\s*(?:№|n|no\.?|#)\s*([\w\-/.]+)"
    m = re.search(num_rx + r"\s+от\s+" + DATE_RX, flat, re.I)
    if m:
        res["number"], res["date"] = m.group(1).strip("."), to_date(m.group(2))
    else:
        m = re.search(num_rx, flat, re.I)
        if m:
            res["number"] = m.group(1).strip(".")
        m = re.search(r"дата\s+(?:подписания|заключения)\s*:?\s*" + DATE_RX, flat, re.I)
        if not m and res.get("number"):
            pos = flat.find(res["number"])
            m = re.search(DATE_RX, flat[pos: pos + 400], re.I)
        if not m:
            m = re.search(DATE_RX, flat[:800], re.I)
        if m:
            res["date"] = to_date(m.group(1))
    m, c = _find(clauses, r"(?:возникши\w*|действует|вступает в силу)\s+с\s+" + DATE_RX, ("term", "other"))
    if m:
        res["valid_from"] = to_date(m.group(1))
        ev["valid_from"] = _ev(c, m)

    # Стороны и ИНН
    inns = find_inns(text)
    res["inns"] = inns
    others = [x for x in inns if x["inn"] != own_inn]
    if own_inn:
        own = next((x for x in inns if x["inn"] == own_inn), None)
        role = next((r for r in (role_by_name(text, n) for n in [own_name, *(own_aliases or [])]) if r), None) \
            or (own["role"] if own else None)
        if not role and counterparty_name:
            cp_role = role_by_name(text, counterparty_name)
            role = {"seller": "buyer", "buyer": "seller"}.get(cp_role)
        if not role and others and others[0]["role"]:
            role = "buyer" if others[0]["role"] == "seller" else "seller"
        if not own:
            res["warnings"].append("ИНН нашей организации в тексте договора не найден")
        if role == "seller":
            res["direction"] = "sale"
        elif role == "buyer":
            res["direction"] = "purchase"
        else:
            res["warnings"].append("Не удалось определить роль организации в договоре (заказчик/покупатель или исполнитель/"
                                   "поставщик) — укажите направление вручную")
    if others:
        res["counterparty_inn"] = others[0]["inn"]
    names = party_names(text)
    cp_role = {"purchase": "seller", "sale": "buyer"}.get(res.get("direction"))
    if cp_role and names.get(cp_role):
        res["counterparty_name"] = names[cp_role][:500]
    res["bank_accounts"] = find_accounts(text)

    # Предмет
    main = [c for c in clauses if c["number"] and "." in c["number"] and not c.get("appendix")]
    subj_clause = next((c for c in main if re.search(
        r"предмет\w*\s+(?:настоящего\s+)?договора\s+явля|предоставляет[^.]{0,80}в\s+(?:суб)?аренду|принимает\s+в\s+(?:суб)?аренду"
        r"|обязуется\s+(?:оказать|оказывать|выполнить|поставить|передать|продать)", c["text"], re.I)), None) \
        or next((c for c in main if c["category"] == "subject"), None)
    if subj_clause:
        res["subject"] = subj_clause["text"][:1000]
        ev["subject"] = _ev(subj_clause, None)
    def subject_kind(t: str) -> str | None:
        if re.search(r"оказ\w* .{0,40}услуг|услуг\w* .{0,30}оказ|xizmat|в\s+(?:суб)?аренду|арендн\w+\s+плат", t):
            return "services"
        if re.search(r"выполн\w* .{0,40}работ|подряд", t):
            return "works"
        if re.search(r"постав\w* .{0,60}(?:товар|продукци)|постав\w*\s+и\s+передать|купли-продажи|поставщик обязуется передать"
                     r"|поставк|обязуется\s+(?:передать|продать)\b.{0,60}(?:товар|продукци)", t):
            return "goods"
        return None

    # сначала по пункту о предмете (в остальном тексте «услуги» встречаются и в договорах поставки), затем по всему тексту
    low = (text or "").lower()
    st = subject_kind((res.get("subject") or "").lower()) or subject_kind(low) or "other"
    res["subject_type"] = st

    # Сумма и тип суммы
    m, c = _find(clauses, r"(?:общая\s+)?(?:сумма|стоимость|цена)[^.]{0,80}?(?:составляет|составит|равна|:|—|-)\s*" + NUM
                 + r"\s*(?:\([^)]*\)\s*)?" + CUR_RX + "?", ("price", "payment"))
    if m:
        res["amount"] = to_number(m.group(1))
        cur = (m.group(2) or "").lower()
        res["currency"] = {"долл": "USD", "usd": "USD", "$": "USD", "евро": "EUR", "eur": "EUR", "€": "EUR",
                           "руб": "RUB", "rub": "RUB"}.get(cur, "UZS")
        ev["amount"] = _ev(c, m)
    else:  # сумма только прописью: «Общая сумма Договора составляет: Пять миллионов … сум»
        m, c = _find(clauses, r"(?:общая\s+)?(?:сумма|стоимость)\s+договора[^.]{0,40}?(?:составляет|составит|равна)\s*:?\s*"
                     r"([а-яё ]{4,200}?)\s+(?:сум|сўм|узбекских\s+сум)", ("price", "payment"))
        value = ru_words_to_int(m.group(1)) if m else None
        if value and value >= 1000:
            res["amount"], res["currency"] = float(value), "UZS"
            ev["amount"] = _ev(c, m)
            res["warnings"].append(f"Сумма договора указана только прописью — распознана как {fmt_num(value)} сум, проверьте.")
    m, c = _find(main, r"(?:ежемесячн\w+\s+)?(?:арендн\w+|абонентск\w+)\s+плат\w*[^;]{0,120}?составляет\s+" + NUM, ("price", "payment"))
    if not m:  # «стоимость аренды в месяц составляет …», «… составляет 5 000 000 сум в месяц»
        m, c = _find(main, r"(?:аренд\w*|абонентск\w*|пользовани\w*)[^;]{0,120}?(?:составляет|составит)\s+" + NUM
                     + r"\s*(?:\([^)]*\)\s*)?" + CUR_RX + r"?[^.;]{0,40}?(?:в\s+месяц|ежемесячно|за\s+(?:один\s+|каждый\s+)?месяц)",
                     ("price", "payment"))
    if m:
        res["monthly_amount"] = to_number(m.group(1))
        ev["monthly_amount"] = _ev(c, m)
    for w in amount_words_mismatches(main):
        res["warnings"].append(w["text"])
    if re.search(r"бессуммов|не является суммов|рамочн", low):
        res["amount_type"] = "no_amount"
    elif re.search(r"по факту (?:оказан|постав|выполн)|определяется (?:на основании|по) (?:акт|счет|счёт|спецификац|заявк)"
                   r"|согласно (?:спецификациям|заявкам|счетам)", low) and not res.get("amount"):
        res["amount_type"] = "by_fact"
    elif res.get("amount") and re.search(r"не (?:более|превыша)\w*|предельн|лимит",
                                         " ".join(c["text"] for c in clauses if c["category"] == "price").lower()):
        res["amount_type"] = "ceiling"
    else:
        res["amount_type"] = "fixed" if res.get("amount") else "by_fact"
    if re.search(r"(?:в том числе|включая|включа\w*|с учетом|с учётом)\s+ндс", low):
        res["vat_included"] = True
    elif re.search(r"без (?:учета |учёта )?ндс|ндс не облага", low):
        res["vat_included"] = False
    m = re.search(r"ндс\D{0,25}(\d{1,2})\s*%", low)
    if m:
        res["vat_rate"] = float(m.group(1))

    # Срок действия
    m, c = _find(clauses, r"(?:действует|действия|вступает в силу|срок\s+(?:суб)?аренды|срок\s+договора)(?:(?!\.\s).){0,160}?(?:\bдо|\bпо)\s+" + DATE_RX, ("term", "other"))
    if m:
        res["valid_to"] = to_date(m.group(1))
        ev["valid_to"] = _ev(c, m)
    m, c = _find(clauses, r"(пролонгир\w*|продлева\w*\s+на\s+(?:каждый\s+)?(?:следующий|последующий)|автоматически продл\w*)",
                 ("term", "other"))
    res["auto_prolongation"] = bool(m)
    if m:
        ev["auto_prolongation"] = _ev(c, m)

    # Оплата
    pay = clauses_of(clauses, "payment")
    if pay:
        res["payment_terms"] = " ".join(f"{c['number'] or ''} {c['text']}" for c in pay)[:2000]
        ev["payment_terms"] = _ev(pay[0], None)
    m, c = _find(pay, r"не позднее\s+(\d{1,2})\s*(?:\([^)]*\)\s*)?числа\s+месяца,?\s+следующего\s+за", ("payment",))
    if m:
        res["payment_day_of_next_month"] = int(m.group(1))
        ev["payment_day_of_next_month"] = _ev(c, m)
    m, c = None, None
    pm, pc = None, None  # срок предоплаты: «в течение N дней с момента подписания договора производит предварительную оплату»
    for cl in pay:
        for mm in re.finditer(r"в\s+течени[еи]\s+(\d{1,3})\s*(?:\([^)]*\)\s*)?(банковских|рабочих|календарных)?\s*дн", cl["text"], re.I):
            a = max(cl["text"].rfind(". ", 0, mm.start()), cl["text"].rfind("; ", 0, mm.start()))
            b = cl["text"].find(". ", mm.end())
            ctx_s = cl["text"][a + 1: b if b > 0 else len(cl["text"])].lower()  # предложение с найденным сроком
            if re.search(r"перв\w+\s+месяц|обеспечени|обеспечительн|возвра|недостающ|залог|депозит", ctx_s):
                continue
            if (re.search(r"с\s+(?:момента|даты)\s+(?:подписания|заключения)|предварительн\w*\s+оплат|предоплат|аванс", ctx_s)
                    and not re.search(r"оставш|остат|окончательн", ctx_s)):
                if pm is None:
                    pm, pc = mm, cl
                continue
            m, c = mm, cl
            break
        if m:
            break
    if pm:
        res["prepayment_days"] = int(pm.group(1))
        ev["prepayment_days"] = _ev(pc, pm)
    m2, c2 = _find(pay, r"не позднее\s+(\d{1,2}|" + "|".join(ORDINAL_DAYS) + r")[-\w]*\s*(?:\([^)]*\)\s*)?числа\s+"
                        r"(?:каждого\s+)?(?:текущего|расч[её]тного|оплачиваемого)\s+месяца")
    if m2:
        g = m2.group(1).lower()
        res["payment_day_of_current_month"] = int(g) if g.isdigit() else ORDINAL_DAYS[g]
        ev["payment_day_of_current_month"] = _ev(c2, m2)
    if m:
        res["payment_days"] = int(m.group(1))
        ev["payment_days"] = _ev(c, m)
    # день оплаты периодической платы: аванс до N числа текущего месяца имеет приоритет над «N числа следующего месяца»
    if res.get("payment_day_of_current_month"):
        res["payment_day"], res["payment_day_month"] = res["payment_day_of_current_month"], "current"
        ev["payment_day"] = ev["payment_day_of_current_month"]
    elif res.get("payment_day_of_next_month"):
        res["payment_day"], res["payment_day_month"] = res["payment_day_of_next_month"], "next"
        ev["payment_day"] = ev["payment_day_of_next_month"]
    m, c = _find(clauses, r"(?:предоплат\w*|аванс\w*|предварительн\w*\s+оплат\w*)[^.]{0,40}?(\d{1,3})\s*%|(\d{1,3})\s*%\s*(?:предоплат|аванс)", ("payment",))
    if m:
        res["prepayment_percent"] = float(m.group(1) or m.group(2))
        ev["prepayment_percent"] = _ev(c, m)

    for key, cat in (("delivery_terms", "delivery"), ("acceptance_terms", "acceptance"),
                     ("liability_terms", "liability"), ("termination_terms", "termination")):
        cl = clauses_of(clauses, cat)
        if cl:
            res[key] = " ".join(f"{c['number']} {c['text']}" for c in cl)[:3000]
            ev[key] = _ev(cl[0], None)

    # Требуемые документы
    req = []
    for code, rx in (("act_services", r"акт\w*\s+(?:об\s+)?оказан\w*\s+услуг"), ("act_works", r"акт\w*\s+выполненн\w*\s+работ"),
                     ("waybill", r"накладн"), ("acceptance_act", r"акт\w*\s+при[её]ма-передачи"),
                     ("specification", r"спецификац"), ("invoice", r"сч[её]т[а-я]*-фактур|эсф")):
        if re.search(rx, low):
            req.append(code)
    if not any(x in req for x in ("act_services", "act_works", "waybill", "acceptance_act")):
        if st == "services" and re.search(r"\bакт", low):
            req.append("act_services")
        elif st == "works" and re.search(r"\bакт", low):
            req.append("act_works")
    res["required_documents"] = req
    res["clauses"] = clauses
    return res


# ------------------------------------------------------------------ доп. соглашение


def parse_supplement(text: str) -> dict:
    low = (text or "").lower()
    res: dict = {"evidence": {}, "changes": []}
    m = re.search(r"(?:дополнительное соглашение|доп\.?\s*соглашение)\s*(?:№|n)\s*([\w\-/.]+)", low)
    if m:
        res["number"] = m.group(1).strip(".")
    m = re.search(r"к\s+(?:договору|контракту)\s*(?:№|n)\s*([\w\-/.]+)(?:\s+от\s+" + DATE_RX + ")?", low)
    if m:
        res["contract_number"] = m.group(1).strip(".")
        if m.group(2):
            res["contract_date"] = to_date(m.group(2))
    m = re.search(DATE_RX, low[:600])
    if m:
        res["date"] = to_date(m.group(1))
    clauses = split_clauses(text)
    m, c = _find(clauses, r"(?:сумм\w*|стоимост\w*)[^.]{0,120}?(?:составляет|составит|увелич\w*\s+до|уменьш\w*\s+до|изложить[^.]*?)\s*"
                 + NUM)
    monthly = re.compile(r"в\s+месяц|ежемесячн|за\s+(?:один\s+|каждый\s+)?месяц|арендн\w*\s+плат|абонентск\w*\s+плат", re.I)
    if m and monthly.search(c["text"]):
        m = None  # сумма в месяц (аренда, абонентская плата) — это не общая сумма договора
    if m:
        res["new_amount"] = to_number(m.group(1))
        res["changes"].append({"field": "amount", "clause": c["number"], "text": _ev(c, m)["text"]})
    m, c = _find(clauses, r"(?:арендн\w*|абонентск\w*|ежемесячн\w*)\s+плат\w*(?:(?!\.\s).){0,120}?(?:составляет|составит|устанавлива\w*"
                 r"|в\s+размере|увелич\w*\s+до|уменьш\w*\s+до|изложить[^.]*?)\s*" + NUM)
    if not m:
        m, c = _find(clauses, r"(?:аренд\w*|абонентск\w*|пользовани\w*)(?:(?!\.\s).){0,120}?(?:составляет|составит)\s+" + NUM
                     + r"\s*(?:\([^)]*\)\s*)?" + CUR_RX + r"?[^.;]{0,40}?(?:в\s+месяц|ежемесячно|за\s+(?:один\s+|каждый\s+)?месяц)")
    if m:
        res["new_monthly_amount"] = to_number(m.group(1))
        res["changes"].append({"field": "monthly_amount", "clause": c["number"], "text": _ev(c, m)["text"]})
    m, c = _find(clauses, r"(?:срок\w*\s+действия|действует|продл\w*)[^.]{0,120}?(?:до|по)\s+" + DATE_RX)
    if m:
        res["new_valid_to"] = to_date(m.group(1))
        res["changes"].append({"field": "valid_to", "clause": c["number"], "text": _ev(c, m)["text"]})
    m, c = _find(clauses, r"(?:оплат\w*|расч[её]т\w*)[^.]{0,80}в\s+течени[еи]\s+(\d{1,3})")
    if m:
        res["new_payment_days"] = int(m.group(1))
        res["new_payment_terms"] = c["text"][:1000]
        res["changes"].append({"field": "payment_terms", "clause": c["number"], "text": _ev(c, m)["text"]})
    m, c = _find(clauses, r"предмет\w*[^.]{0,80}(?:изложить|дополнить|изменить)")
    if m:
        res["new_subject"] = c["text"][:1000]
        res["changes"].append({"field": "subject", "clause": c["number"], "text": _ev(c, m)["text"]})
    m, c = _find(clauses, r"реквизит\w*[^.]{0,80}(?:изложить|изменить|читать)")
    if m:
        res["new_requisites"] = c["text"][:1000]
        res["changes"].append({"field": "requisites", "clause": c["number"], "text": _ev(c, m)["text"]})
    m = re.search(r"вступает в силу\s+(?:с\s+)?" + DATE_RX, low)
    if m:
        res["effective_from"] = to_date(m.group(1))
    res["clauses"] = clauses
    return res


# ------------------------------------------------------------------ акты / накладные


def parse_primary(text: str, kind: str) -> dict:
    low = (text or "").lower()
    res: dict = {"doc_type": kind if kind in ("act_services", "act_works", "waybill", "acceptance_act") else "other"}
    m = re.search(r"(?:акт|накладная|№)\s*(?:№|n)?\s*([\w\-/]+)\s+от\s+" + DATE_RX, low)
    if m:
        res["number"], res["date"] = m.group(1), to_date(m.group(2))
    m = re.search(r"(?:договор\w*|контракт\w*)\s*(?:№|n)\s*([\w\-/.]+)(?:\s+от\s+" + DATE_RX + ")?", low)
    if m:
        res["contract_number"] = m.group(1).strip(".")
        if m.group(2):
            res["contract_date"] = to_date(m.group(2))
    m = re.search(r"(?:всего|итого)[^\d\n]{0,40}(?:с\s+ндс|к оплате)?[^\d\n]{0,20}" + NUM, low)
    if m:
        res["total_amount"] = to_number(m.group(1))
    # сумма НДС: «в том числе НДС 12%: 12 000», «НДС: 12 000»; «итого с НДС» / «без НДС» — не сумма налога
    m = re.search(r"(?<!\bс\s)(?<!\bбез\s)(?<!\bс\sучетом\s)(?<!\bс\sучётом\s)\bндс[^\d\n]{0,25}(?:\d{1,2}\s*%[^\d\n]{0,10})?" + NUM, low)
    if m:
        res["vat_amount"] = to_number(m.group(1))
    inns = find_inns(text)
    res["inns"] = inns
    return res


# ------------------------------------------------------------------ ЭСФ


def _ci(d: dict, *keys, default=None):
    """Регистронезависимый доступ к ключам JSON ЭСФ (поддержка вариантов написания)."""
    if not isinstance(d, dict):
        return default
    low = {k.lower(): v for k, v in d.items()}
    for k in keys:
        v = low.get(k.lower())
        if v not in (None, ""):
            return v
    return default


def parse_esf_json(obj) -> dict:
    """Разбор JSON ЭСФ в формате soliq.uz / Didox (FacturaDoc, ContractDoc, SellerTin, ProductList.Products …)."""
    if isinstance(obj, dict) and "data" in obj and isinstance(obj["data"], dict):
        obj = obj["data"]
    if isinstance(obj, dict) and _ci(obj, "document") and isinstance(_ci(obj, "document"), dict):
        obj = _ci(obj, "document")
    fd = _ci(obj, "FacturaDoc", default={}) or {}
    cd = _ci(obj, "ContractDoc", default={}) or {}
    seller = _ci(obj, "Seller", default={}) or {}
    buyer = _ci(obj, "Buyer", default={}) or {}
    pl = _ci(obj, "ProductList", default={}) or {}
    products = _ci(pl, "Products", default=[]) if isinstance(pl, dict) else (pl or [])
    items = []
    for i, p in enumerate(products or [], start=1):
        qty = to_number(_ci(p, "Count", "Quantity"))
        price = to_number(_ci(p, "Summa", "Price", "BaseSumma"))
        amount = to_number(_ci(p, "DeliverySum", "DeliveryCost", "Amount"))
        vat_rate = to_number(_ci(p, "VatRate"))
        vat_sum = to_number(_ci(p, "VatSum", "VatAmount"))
        total = to_number(_ci(p, "DeliverySumWithVat", "DeliveryCostWithVat", "Total"))
        without_vat = str(_ci(p, "WithoutVat", default="")).lower() in ("true", "1")
        if amount is None and qty is not None and price is not None:
            amount = round(qty * price, 2)
        if total is None and amount is not None:
            total = round(amount + (vat_sum or 0), 2)
        items.append({"position": int(to_number(_ci(p, "OrdNo")) or i), "catalog_code": _ci(p, "CatalogCode"),
                      "name": str(_ci(p, "Name", "CatalogName", default="")), "unit": str(_ci(p, "PackageName", "MeasureId", "Unit", default="") or "")[:50],
                      "quantity": qty, "price": price, "amount": amount,
                      "vat_rate": None if without_vat else vat_rate, "vat_amount": vat_sum or 0, "total": total})
    base = round(sum(x["amount"] or 0 for x in items), 2)
    vat = round(sum(x["vat_amount"] or 0 for x in items), 2)
    total = round(sum(x["total"] or 0 for x in items), 2)
    ftype = str(_ci(obj, "FacturaType", default="0"))
    kind = {"0": "standard", "1": "standard", "2": "corrective", "3": "additional", "4": "corrective"}.get(ftype, "standard")
    if _ci(obj, "OldFacturaDoc"):
        kind = "corrective"
    return {
        "number": str(_ci(fd, "FacturaNo", default="") or _ci(obj, "FacturaNo", "Number", default="")),
        "date": to_date(_ci(fd, "FacturaDate") or _ci(obj, "FacturaDate", "Date")),
        "contract_number": _ci(cd, "ContractNo") or _ci(obj, "ContractNo"),
        "contract_date": to_date(_ci(cd, "ContractDate") or _ci(obj, "ContractDate")),
        "external_id": _ci(obj, "FacturaId", "Id", "DocumentId"),
        "seller_inn": norm_inn(_ci(obj, "SellerTin") or _ci(seller, "Tin")),
        "seller_name": _ci(seller, "Name") or _ci(obj, "SellerName"),
        "seller_account": _ci(seller, "Account"),
        "seller_bank_mfo": _ci(seller, "BankId"),
        "seller_address": _ci(seller, "Address"),
        "seller_vat_reg_code": _ci(seller, "VatRegCode"),
        "buyer_inn": norm_inn(_ci(obj, "BuyerTin") or _ci(buyer, "Tin")),
        "buyer_name": _ci(buyer, "Name") or _ci(obj, "BuyerName"),
        "kind": kind,
        "items": items,
        "amount_without_vat": base,
        "vat_amount": vat,
        "total_amount": total,
        "currency": "UZS",
    }


def parse_esf_text(text: str) -> dict:
    """Разбор печатной формы ЭСФ (PDF/скан). Менее надёжно, чем JSON — результат обязательно проверяется пользователем."""
    low = (text or "").lower()
    res: dict = {"items": []}
    m = re.search(r"(?:сч[её]т-фактура|hisob-faktura)\s*(?:№|n)?\s*([\w\-/]+)\s*(?:от|sana)?\s*" + DATE_RX, low)
    if m:
        res["number"], res["date"] = m.group(1), to_date(m.group(2))
    m = re.search(r"(?:договор\w*|контракт\w*|shartnoma)\s*(?:№|n)\s*([\w\-/.]+)(?:\s+от\s+" + DATE_RX + ")?", low)
    if m:
        res["contract_number"] = m.group(1).strip(".")
        if m.group(2):
            res["contract_date"] = to_date(m.group(2))
    inns = find_inns(text)
    sellers = [x for x in inns if x["role"] == "seller"]
    buyers = [x for x in inns if x["role"] == "buyer"]
    if sellers:
        res["seller_inn"] = sellers[0]["inn"]
    elif inns:
        res["seller_inn"] = inns[0]["inn"]
    if buyers:
        res["buyer_inn"] = buyers[0]["inn"]
    elif len(inns) > 1:
        res["buyer_inn"] = inns[1]["inn"]
    m = re.search(r"(?:итого|всего|jami)[^\d\n]{0,30}" + NUM + r"[^\d\n]{1,20}" + NUM + r"[^\d\n]{1,20}" + NUM, low)
    if m:
        a, b, c = (to_number(m.group(i)) for i in (1, 2, 3))
        # обычно: стоимость без НДС, НДС, всего
        res["amount_without_vat"], res["vat_amount"], res["total_amount"] = a, b, c
    res["currency"] = "UZS"
    return res


def same_number(a, b) -> bool:
    from app.services.normalize import norm_docnum

    return bool(a) and bool(b) and norm_docnum(a) == norm_docnum(b)


def mentions(text: str, number: str | None) -> bool:
    """Упоминается ли номер документа в тексте (например, в назначении платежа)."""
    if not number or not text:
        return False
    n = re.escape(str(number).strip())
    return re.search(r"(?:№|n|no|#|\s)\s*" + n + r"(?![\w/])", " " + text, re.I) is not None


__all__ = ["classify", "didox_stamp", "split_didox_stamp", "DOC_KIND_TITLES", "split_clauses", "parse_contract", "parse_supplement", "parse_primary", "parse_esf_json",
           "parse_esf_text", "find_inns", "same_number", "mentions", "digits", "date"]


def didox_json_kind(obj) -> str:
    """Вид документа JSON из архива Didox/роуминга: invoice | act | waybill | other."""
    if not isinstance(obj, dict):
        return "other"
    if isinstance(obj.get("data"), dict):
        obj = obj["data"]
    if _ci(obj, "FacturaDoc") or _ci(obj, "FacturaNo"):
        return "invoice"
    if _ci(obj, "ActDoc"):
        return "act"
    if _ci(obj, "WaybillDoc"):
        return "waybill"
    return "other"


def parse_act_json(obj) -> dict:
    """Акт выполненных работ/оказанных услуг из роуминга (ActDoc, ProductList.Products: Count, Summa — цена без НДС,
    TotalSum — сумма с НДС). НДС по строке = TotalSum − Count×Summa (ставка в документе не передаётся)."""
    ad = _ci(obj, "ActDoc", default={}) or {}
    cd = _ci(obj, "ContractDoc", default={}) or {}
    pl = _ci(obj, "ProductList", default={}) or {}
    items = []
    for i, p in enumerate(_ci(pl, "Products", default=[]) or [], start=1):
        qty, price, total = to_number(_ci(p, "Count")), to_number(_ci(p, "Summa")), to_number(_ci(p, "TotalSum"))
        amount = round(qty * price, 2) if qty is not None and price is not None else None
        if qty == 0 and total is not None:  # количество не указано — сумма строки = итог
            amount = None
        vat = round(total - amount, 2) if total is not None and amount is not None else None
        items.append({"name": str(_ci(p, "Name", "CatalogName", default="")), "unit": str(_ci(p, "PackageName", "MeasureId", default="") or "")[:50],
                      "quantity": qty or None, "price": price, "amount": amount, "vat_rate": None, "vat_amount": vat, "total": total})
    total = round(sum(x["total"] or 0 for x in items), 2)
    base = round(sum((x["amount"] if x["amount"] is not None else (x["total"] or 0)) for x in items), 2)
    return {"doc_type": "act_services", "number": str(_ci(ad, "ActNo", default="") or "").strip(), "date": to_date(_ci(ad, "ActDate")),
            "text": _ci(ad, "ActText"), "contract_number": _ci(cd, "ContractNo"), "contract_date": to_date(_ci(cd, "ContractDate")),
            "external_id": _ci(obj, "ActId"), "seller_inn": norm_inn(_ci(obj, "SellerTin")), "buyer_inn": norm_inn(_ci(obj, "BuyerTin")),
            "seller_name": _ci(obj, "SellerName"), "buyer_name": _ci(obj, "BuyerName"), "items": items,
            "amount_without_vat": base, "vat_amount": round(total - base, 2), "total_amount": total}


def parse_waybill_json(obj) -> dict:
    """Товарно-транспортная накладная (ТТН) из роуминга: грузоотправитель — продавец, грузополучатель — покупатель."""
    wd = _ci(obj, "WaybillDoc", default={}) or {}
    cd = _ci(obj, "ContractDoc", default={}) or {}
    consignor, consignee = _ci(obj, "Consignor", default={}) or {}, _ci(obj, "Consignee", default={}) or {}
    items = []
    for way in ("Roadway", "Railway", "Airway", "Shipway"):
        w = _ci(obj, way)
        if not isinstance(w, dict):
            continue
        for g in _ci(w, "ProductGroups", default=[]) or []:
            for p in _ci(_ci(g, "ProductInfo", default={}), "Products", default=[]) or []:
                qty, price, amount = to_number(_ci(p, "Amount")), to_number(_ci(p, "Price")), to_number(_ci(p, "DeliverySum"))
                items.append({"name": str(_ci(p, "ProductName", "CatalogName", default="")),
                              "unit": str(_ci(p, "PackageName", default="") or "")[:50], "quantity": qty, "price": price,
                              "amount": amount, "vat_rate": None, "vat_amount": None, "total": amount})
    total = round(sum(x["amount"] or 0 for x in items), 2)
    return {"doc_type": "waybill", "number": str(_ci(wd, "WaybillNo", default="") or "").strip(), "date": to_date(_ci(wd, "WaybillDate")),
            "text": None, "contract_number": _ci(cd, "ContractNo"), "contract_date": to_date(_ci(cd, "ContractDate")),
            "external_id": _ci(obj, "WaybillLocalId", "WaybillId"),
            "seller_inn": norm_inn(_ci(consignor, "TinOrPinfl", "Tin")), "buyer_inn": norm_inn(_ci(consignee, "TinOrPinfl", "Tin")),
            "seller_name": _ci(consignor, "Name"), "buyer_name": _ci(consignee, "Name"), "items": items,
            "amount_without_vat": total, "vat_amount": None, "total_amount": total}
