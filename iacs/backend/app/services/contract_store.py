"""Создание договора: общая часть для ручного ввода (API) и импорта из архива Didox."""
from app.core import audit
from app.models import Contract, ContractClause, ContractRedaction, StoredFile
from app.services import parsing
from app.services.contract_analysis import analyze_contract
from app.services.norms import NormBook
from app.services.terms import contract_label

CONTRACT_FIELDS = ("direction", "number", "date", "subject", "subject_type", "amount", "currency", "amount_type", "vat_included",
                   "vat_rate", "valid_from", "valid_to", "auto_prolongation", "payment_terms", "payment_days", "prepayment_percent", "prepayment_days",
                   "monthly_amount", "payment_day", "payment_day_month",
                   "delivery_terms", "acceptance_terms", "liability_terms", "special_terms", "termination_terms",
                   "required_documents")


def load_text(ctx, c: Contract):
    """Текст договора из файла и его разбивка на пункты (ссылки «условие → пункт» в заключениях)."""
    if c.file_id:
        f = ctx.get(StoredFile, c.file_id)
        c.text = f.extracted_text
    if c.text:
        for old in list(c.clauses):
            ctx.db.delete(old)
        ctx.db.flush()
        for i, cl in enumerate(parsing.split_clauses(c.text)):
            ctx.db.add(ContractClause(contract_id=c.id, position=i, number=cl["number"], title=cl.get("title"),
                                      text=cl["text"][:20000], category=cl["category"]))
        c.extracted = {**(c.extracted or {}), "evidence": parsing.parse_contract(c.text, ctx.org.inn, ctx.org.name).get("evidence", {})}


def scan_prices(ctx, c: Contract) -> dict | None:
    """Таблицы цен в файле договора (или в тексте, если файла нет); результат сохраняется в extracted["prices"]."""
    from app.services import storage
    from app.services.extraction import extract_tables
    from app.services.price_items import find_prices

    tables = []
    if c.file_id:
        f = ctx.get(StoredFile, c.file_id)
        try:
            tables = extract_tables(storage.read_bytes(f), f.original_name)
        except OSError:
            tables = []
    found = find_prices(c.text or "", tables)
    c.extracted = {**(c.extracted or {}), "prices": found}
    return found


def create_contract(ctx, d: dict, audit_details: str | None = None) -> Contract:
    """d — поля договора (counterparty_id уже определён). Сохраняет первоначальную редакцию, журнал и проверку договора."""
    c = Contract(organization_id=ctx.org_id, created_by=ctx.user.id, **d)
    ctx.db.add(c)
    ctx.db.flush()
    load_text(ctx, c)
    if c.text:
        ctx.db.add(ContractRedaction(organization_id=ctx.org_id, contract_id=c.id, label="Первоначальная редакция",
                                     file_id=c.file_id, text=c.text, created_by=ctx.user.id))
    audit.log(ctx, "create", "contract", c.id, contract_label(c),
              audit.snapshot(c, ["number", "date", "counterparty_id", "amount", "amount_type", "currency", "valid_to", "subject_type",
                                 "status"]), details=audit_details)
    scan_prices(ctx, c)
    ctx.db.flush()
    ctx.db.refresh(c)
    c.analysis = analyze_contract(c, ctx.org, c.counterparty, book=NormBook(ctx.db))
    return c
