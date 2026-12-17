"""Стартовая законодательная база.

ВАЖНО. Ни одна норма здесь не имеет статуса «verified»: статус «проверена» присваивает только
ответственный сотрудник после сверки с официальным текстом на lex.uz (раздел «Налоговый контроль →
Законодательная база»). Где номер статьи не удалось подтвердить, поле article пустое, а в
verification_note указано, что требуется уточнение. Номера статей со статусом secondary_source
подтверждены публикациями buxgalter.uz / prg.kz (редакция НК на 2026 г.), но не первоисточником.
"""
from datetime import date

NK = "Налоговый кодекс Республики Узбекистан"
NK_URL = "https://lex.uz/docs/4674893"

NORMS = [
    dict(code="NK_241", act_name=NK, article="241", title="Место реализации услуг",
         summary="По общему правилу местом реализации услуг признаётся территория Республики Узбекистан, если "
                 "покупатель осуществляет деятельность или находится в Узбекистане; статья содержит специальные "
                 "правила (недвижимость, фактическое оказание, электронные услуги).",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Подтверждено публикациями buxgalter.uz; сверить текст статьи на lex.uz."),
    dict(code="NK_266", act_name=NK, article="266", title="Право на зачёт (вычет) НДС",
         summary="Условия отнесения входящего НДС в зачёт: приобретение для целей облагаемой деятельности, "
                 "подтверждение счётом-фактурой и др.",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Номер статьи подтверждён вторичным источником (prg.kz, ред. 17.03.2026). "
                           "Конкретные условия — сверить с текстом статьи."),
    dict(code="NK_267", act_name=NK, article="267", title="Суммы НДС, не принимаемые к зачёту",
         summary="Перечень случаев, когда входящий НДС не относится в зачёт.",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Подтверждено ссылкой в тексте НК (prg.kz); сверить перечень на lex.uz."),
    dict(code="NK_VAT_RATE", act_name=NK, article=None, title="Ставка НДС",
         summary="Основная ставка НДС — 12% (с 01.01.2023). Ставка 0% — экспорт и иные случаи по НК.",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Номер статьи не подтверждён (предположительно ст. 258). Уточнить по lex.uz."),
    dict(code="UP100_SIMPLIFIED_VAT", act_name="Указ Президента РУз УП-100 от 26.05.2026", article=None,
         title="Упрощённый НДС 6%",
         summary="С 01.06.2026 для отдельных категорий плательщиков — упрощённый НДС 6% от оборота без зачёта "
                 "входящего НДС. Покупатель не принимает к зачёту НДС по ЭСФ, выставленным по ставке 6%, "
                 "если иное не предусмотрено — требует подтверждения.",
         source_url=None, verification_status="needs_verification",
         verification_note="Источник — обзоры buxgalter.uz. Порядок зачёта у покупателя проверить по тексту Указа и НК."),
    dict(code="NK_351", act_name=NK, article="351", title="Порядок исчисления и удержания налога с доходов нерезидента",
         summary="Налог с доходов нерезидента, не связанных с постоянным учреждением, исчисляется и удерживается "
                 "налоговым агентом, выплачивающим доход, при каждой выплате.",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Цитата подтверждена публикацией gov.uz/soliq и buxgalter.uz."),
    dict(code="NK_NONRES_RATE", act_name=NK, article=None, title="Ставки налога на доходы нерезидента у источника",
         summary="Доходы нерезидента от источников в РУз облагаются у источника выплаты; для большинства "
                 "доходов от услуг применяется ставка 20%, если СИДН не предусматривает иное "
                 "(при наличии подтверждённого резидентства).",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Ставка 20% подтверждена комментариями buxgalter.uz; номер статьи (предположительно ст. 353) "
                           "не подтверждён первоисточником."),
    dict(code="NK_382", act_name=NK, article="382", title="НДФЛ с доходов физических лиц — нерезидентов",
         summary="При выплате дохода физлицу-нерезиденту удерживается НДФЛ (а не налог на прибыль).",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Подтверждено публикацией buxgalter.uz."),
    dict(code="NK_VAT_NONRES", act_name=NK, article=None, title="НДС по услугам нерезидента (импорт услуг)",
         summary="Если местом реализации услуг нерезидента признаётся Узбекистан, НДС исчисляет и уплачивает "
                 "покупатель — налоговый агент; при праве на зачёт — принимает к зачёту.",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Механизм подтверждён публикациями buxgalter.uz; номер статьи НК не подтверждён."),
    dict(code="NK_282", act_name=NK, article="282", title="Электронные услуги нерезидентов",
         summary="Особенности налогообложения услуг в электронной форме, оказываемых нерезидентами.",
         source_url=NK_URL, verification_status="secondary_source",
         verification_note="Ссылка на ст. 282 в связке со ст. 241 — по публикации buxgalter.uz."),
    dict(code="NK_EXPENSE_RECOGNITION", act_name=NK, article=None, title="Критерии признания расходов",
         summary="Расходы признаются при определении налоговой базы, если они обоснованы, связаны с деятельностью, "
                 "направленной на получение дохода, и документально подтверждены.",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Номер статьи не подтверждён. Уточнить по lex.uz."),
    dict(code="NK_NONDEDUCTIBLE", act_name=NK, article=None, title="Расходы, не принимаемые к вычету",
         summary="Перечень расходов, не уменьшающих налоговую базу по налогу на прибыль.",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Номер статьи не подтверждён (предположительно ст. 317). Уточнить по lex.uz."),
    dict(code="NK_PROFIT_RATE", act_name=NK, article=None, title="Ставка налога на прибыль",
         summary="Общая ставка налога на прибыль — 15%.", source_url=NK_URL,
         verification_status="needs_verification", verification_note="Номер статьи не подтверждён."),
    dict(code="NK_ESF", act_name=NK, article=None, title="Электронный счёт-фактура как основание для зачёта НДС",
         summary="Зачёт входящего НДС производится на основании счёта-фактуры, оформленного в электронной форме "
                 "в установленном порядке и подтверждённого (подписанного) сторонами.",
         source_url=NK_URL, verification_status="needs_verification",
         verification_note="Номер статьи и требования к ЭСФ уточнить (НК и Положение о порядке оформления ЭСФ)."),
    dict(code="LAW_ACCOUNTING_PRIMARY", act_name="Закон РУз «О бухгалтерском учёте» (ЗРУ-404 от 13.04.2016)",
         article=None, title="Первичные учётные документы",
         summary="Хозяйственные операции оформляются первичными учётными документами; без первичного документа "
                 "операция не отражается в учёте.",
         source_url=None, verification_status="needs_verification",
         verification_note="Номер статьи не подтверждён. Уточнить по lex.uz."),
    dict(code="LAW_EDO", act_name="Закон РУз «Об электронном документообороте»", article=None,
         title="Юридическая сила электронного документа",
         summary="Электронный документ, подписанный ЭЦП, равнозначен документу на бумаге.",
         source_url=None, verification_status="needs_verification", verification_note="Реквизиты закона и статью уточнить."),
    dict(code="CIVIL_CODE_CONTRACT", act_name="Гражданский кодекс РУз", article=None,
         title="Существенные условия договора",
         summary="Договор считается заключённым при достижении соглашения по всем существенным условиям "
                 "(предмет и условия, названные законом или по заявлению стороны).",
         source_url=None, verification_status="needs_verification", verification_note="Номер статьи уточнить."),
    dict(code="LAW_CONTRACT_BASE", act_name="Закон РУз «О договорно-правовой базе деятельности хозяйствующих субъектов»",
         article=None, title="Ответственность за нарушение договорных обязательств",
         summary="Устанавливает ответственность сторон (неустойка за просрочку оплаты/поставки) и её пределы.",
         source_url=None, verification_status="needs_verification",
         verification_note="Размеры и пределы неустойки уточнить по действующей редакции."),
    dict(code="LAW_CURRENCY", act_name="Закон РУз «О валютном регулировании»", article=None,
         title="Расчёты в иностранной валюте",
         summary="Ограничения на расчёты в иностранной валюте между резидентами; порядок валютных операций с нерезидентами.",
         source_url=None, verification_status="needs_verification", verification_note="Реквизиты и статьи уточнить."),
    dict(code="NSBU_21", act_name="НСБУ № 21 «План счетов бухгалтерского учёта финансово-хозяйственной деятельности»",
         article=None, title="Счета учёта расчётов с поставщиками (6010) и НДС (4410)",
         summary="Корреспонденция счетов по приобретению услуг и учёту НДС.", source_url=None,
         verification_status="needs_verification", verification_note="Сверить с действующей редакцией НСБУ."),
]

RATES = [
    dict(key="vat_standard", title="НДС — основная ставка, %", value=12, effective_from=date(2023, 1, 1),
         norm="NK_VAT_RATE", verification_status="secondary_source"),
    dict(key="vat_simplified", title="Упрощённый НДС, % от оборота", value=6, effective_from=date(2026, 6, 1),
         norm="UP100_SIMPLIFIED_VAT", verification_status="needs_verification"),
    dict(key="profit_tax", title="Налог на прибыль — общая ставка, %", value=15, effective_from=date(2019, 1, 1),
         norm="NK_PROFIT_RATE", verification_status="secondary_source"),
    dict(key="nonres_wht_services", title="Налог у источника с доходов нерезидента от услуг, %", value=20,
         effective_from=date(2020, 1, 1), norm="NK_NONRES_RATE", verification_status="needs_verification"),
]


def seed_norms(db) -> None:
    from sqlalchemy import select

    from app.models import LegalNorm, TaxRate

    by_code = {n.code: n for n in db.scalars(select(LegalNorm))}
    for n in NORMS:
        if n["code"] not in by_code:
            obj = LegalNorm(**n)
            db.add(obj)
            by_code[n["code"]] = obj
    db.flush()
    existing = {(r.key, r.effective_from) for r in db.scalars(select(TaxRate))}
    for r in RATES:
        if (r["key"], r["effective_from"]) not in existing:
            d = dict(r)
            d["norm_id"] = by_code[d.pop("norm")].id
            db.add(TaxRate(**d))
    db.flush()
