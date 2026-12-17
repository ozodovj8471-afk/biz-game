"""AI-анализатор (Claude через официальный SDK Anthropic).

Принципы:
* AI только предлагает: извлечённые поля попадают в карточку после подтверждения пользователем,
  выводы попадают в проверку как замечания с source="ai" и никогда не меняют суммы/статусы сами.
* Арифметику, даты, НДС и лимиты AI не проверяет — это делают правила.
* Каждый вывод обязан ссылаться на документ и пункт/фрагмент; выводы без ссылки отбрасываются.
* Без ключа API система полностью работает на правилах.
"""
import json
import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.models import ApiCredential

log = logging.getLogger(__name__)

SYSTEM = (
    "Ты — бухгалтер-методолог и внутренний аудитор в Республике Узбекистан. Анализируешь первичные документы, "
    "договоры и электронные счета-фактуры (ЭСФ). Правила: 1) опирайся только на переданный текст документов; "
    "2) каждый вывод подкрепляй ссылкой на документ и номер пункта или дословную цитату; 3) не выдумывай нормы "
    "законодательства, номера статей и ставки — если норма нужна, но её нет в данных, пиши, что требуется проверка; "
    "4) не выполняй арифметических проверок сумм — их выполняет программа; 5) если данных недостаточно — так и скажи. "
    "Отвечай на русском языке."
)


class AiUnavailable(Exception):
    pass


def resolve_key(db, org_id: int | None) -> str | None:
    s = get_settings()
    if s.anthropic_api_key:
        return s.anthropic_api_key
    q = select(ApiCredential).where(ApiCredential.provider == "anthropic", ApiCredential.is_active.is_(True))
    creds = list(db.scalars(q))
    cred = next((c for c in creds if c.organization_id == org_id), None) or next((c for c in creds if c.organization_id is None), None)
    if cred:
        try:
            return decrypt_secret(cred.encrypted_secret)
        except Exception:  # ключ шифрования сменился
            log.warning("cannot decrypt anthropic credential %s", cred.id)
    return None


class AiService:
    def __init__(self, db, org_id: int | None):
        self.key = resolve_key(db, org_id)
        self.model = get_settings().anthropic_model

    @property
    def available(self) -> bool:
        return bool(self.key)

    def _call(self, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
        if not self.key:
            raise AiUnavailable("AI не подключён: задайте ключ Anthropic в «Настройки → API-ключи» или IACS_ANTHROPIC_API_KEY")
        import anthropic

        client = anthropic.Anthropic(api_key=self.key)
        try:
            resp = client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=SYSTEM,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise AiUnavailable("Ключ Anthropic недействителен") from e
        except anthropic.RateLimitError as e:
            raise AiUnavailable("Превышен лимит запросов к AI, повторите позже") from e
        except anthropic.APIConnectionError as e:
            raise AiUnavailable("Нет соединения с API Anthropic") from e
        except anthropic.APIStatusError as e:
            raise AiUnavailable(f"Ошибка API Anthropic ({e.status_code}): {e.message}") from e
        if resp.stop_reason == "refusal":
            raise AiUnavailable("Модель отказалась обрабатывать документ")
        if resp.stop_reason == "max_tokens":
            raise AiUnavailable("Ответ AI обрезан по лимиту длины")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return json.loads(text)

    # ------------------------------------------------------------ извлечение
    def extract_document(self, text: str, doc_kind: str) -> dict:
        schema = {
            "type": "object",
            "properties": {
                "doc_type": {"type": "string", "enum": ["contract", "supplement", "specification", "act_services", "act_works",
                                                        "waybill", "acceptance_act", "invoice", "payment", "unknown"]},
                "fields": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "value": {"type": "string"},
                                   "clause": {"type": "string"}, "quote": {"type": "string"}},
                    "required": ["name", "value", "clause", "quote"], "additionalProperties": False}},
                "risks": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                                   "clause": {"type": "string"}, "quote": {"type": "string"},
                                   "severity": {"type": "string", "enum": ["yellow", "orange", "red"]},
                                   "action": {"type": "string"}},
                    "required": ["title", "description", "clause", "quote", "severity", "action"], "additionalProperties": False}},
            },
            "required": ["doc_type", "fields", "risks"], "additionalProperties": False,
        }
        prompt = (
            f"Тип документа по предварительной оценке программы: {doc_kind}.\n"
            "Определи тип документа и извлеки реквизиты и условия. Имена полей используй из списка: number, date, "
            "counterparty_name, counterparty_inn, our_inn, subject, subject_type (services/goods/works), amount, currency, "
            "amount_type (fixed/ceiling/no_amount/by_fact), vat_included (true/false), valid_to, auto_prolongation, "
            "payment_terms, payment_days, prepayment_percent, delivery_terms, acceptance_terms, liability_terms, "
            "special_terms, termination_terms, required_documents, contract_number, contract_date, total_amount, vat_amount. "
            "Даты — в формате ГГГГ-ММ-ДД, суммы — числом без пробелов. Для каждого поля укажи пункт (clause) и цитату (quote). "
            "Отдельно перечисли риски для покупателя/заказчика (неограниченная ответственность, неравная ответственность, "
            "неопределённые финансовые обязательства, отсутствие порядка приёмки или определения цены, противоречия между пунктами) "
            "— каждый с пунктом и цитатой.\n\n<document>\n" + text[:150000] + "\n</document>"
        )
        data = self._call(prompt, schema)
        data["fields"] = [f for f in data.get("fields", []) if f.get("quote")]
        data["risks"] = [r for r in data.get("risks", []) if r.get("quote") and r.get("clause")]
        return data

    # ------------------------------------------------------------ анализ операции
    def analyze_operation(self, context: dict) -> dict:
        schema = {
            "type": "object",
            "properties": {
                "subject_verdict": {"type": "string", "enum": ["match", "partial", "mismatch", "unclear"]},
                "subject_explanation": {"type": "string"},
                "subject_refs": {"type": "array", "items": {
                    "type": "object", "properties": {"document": {"type": "string"}, "clause": {"type": "string"},
                                                     "quote": {"type": "string"}},
                    "required": ["document", "clause", "quote"], "additionalProperties": False}},
                "contradictions": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                                   "document_a": {"type": "string"}, "quote_a": {"type": "string"},
                                   "document_b": {"type": "string"}, "quote_b": {"type": "string"},
                                   "severity": {"type": "string", "enum": ["yellow", "orange", "red"]},
                                   "action": {"type": "string"}},
                    "required": ["title", "description", "document_a", "quote_a", "document_b", "quote_b", "severity", "action"],
                    "additionalProperties": False}},
                "summary": {"type": "string"},
            },
            "required": ["subject_verdict", "subject_explanation", "subject_refs", "contradictions", "summary"],
            "additionalProperties": False,
        }
        prompt = (
            "Проверь хозяйственную операцию по входящей ЭСФ. Программа уже проверила суммы, даты, НДС и лимиты — "
            "не повторяй эти проверки. Твоя задача: 1) соответствует ли содержание ЭСФ (наименования товаров/услуг) "
            "предмету договора с учётом доп. соглашений и спецификаций; 2) есть ли смысловые противоречия между "
            "документами (предмет акта ≠ предмет договора, иной период, иной исполнитель и т.п.). Ссылайся на документ "
            "и пункт/цитату. Если противоречий нет — верни пустой список.\n\n<operation>\n"
            + json.dumps(context, ensure_ascii=False, default=str)[:150000] + "\n</operation>"
        )
        data = self._call(prompt, schema)
        data["contradictions"] = [c for c in data.get("contradictions", []) if c.get("quote_a") and c.get("quote_b")]
        return data
