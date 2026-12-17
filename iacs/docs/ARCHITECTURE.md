# IACS — Intelligent Accounting Control System

Проектный документ (этап 1). Описывает архитектуру, стек, базу данных, связи,
структуру проекта, план разработки, внешние сервисы и оценку сложности.

---

## 1. Общая архитектура

```
                ┌─────────────────────────── Браузер бухгалтера ───────────────────────────┐
                │ React SPA (Ant Design, RU-локаль): панель, контрагенты, договоры, ЭСФ ... │
                └───────────────────────────────▲──────────────────────────────────────────┘
                                                │ HTTPS, JWT (Bearer) + X-Org-Id
┌───────────────────────────────────────────────┴────────────────────────────────────────────┐
│ nginx (статика SPA + reverse-proxy /api)                                                     │
└───────────────────────────────────────────────┬────────────────────────────────────────────┘
                                                │
┌───────────────────────────────────────────────▼────────────────────────────────────────────┐
│ FastAPI (Python 3.12+)                                                                       │
│  api/        — REST-роутеры (auth, orgs, counterparties, contracts, invoices, verification…) │
│  core/       — конфиг, безопасность (JWT, bcrypt, Fernet), права, контекст организации        │
│  services/                                                                                   │
│   ├ storage       — файловое хранилище (локальное; S3-совместимое — тот же интерфейс)        │
│   ├ extraction    — текст из PDF/DOCX/XLSX/изображений; OCR Tesseract (rus, uzb, uzb_cyrl)    │
│   ├ parsing       — детерминированное извлечение: ИНН, даты, суммы, пункты договора, ЭСФ JSON │
│   ├ ai            — подключаемый LLM-провайдер (Anthropic API), только предложения            │
│   ├ terms         — «действующие условия» договора с учётом доп. соглашений на дату           │
│   ├ linking       — поиск и связывание документов (договор, акт, спецификация, платёж)        │
│   ├ verification  — 6-этапная проверка ЭСФ, статусы ЗЕЛЁНЫЙ/ЖЁЛТЫЙ/ОРАНЖЕВЫЙ/КРАСНЫЙ         │
│   ├ tax           — налоговые проверки со ссылками на нормы из законодательной базы          │
│   ├ contract_analysis / diff — риски договора, сравнение редакций                           │
│   ├ payments      — разнесение платежей (частичные, одна платёжка → несколько ЭСФ, авансы)   │
│   ├ importers     — Didox (Excel, JSON ЭСФ), 1С (Excel/CSV: контрагенты, договоры, ОСВ),     │
│   │                 банковская выписка (Excel)                                               │
│   ├ reports       — реестры и отчёты, экспорт XLSX/PDF                                       │
│   └ audit         — журнал действий: кто/когда/что/старое→новое значение                     │
└───────────────┬─────────────────────────────────────────────┬──────────────────────────────┘
                │ SQLAlchemy 2.0                                │ файлы
        ┌───────▼────────┐                             ┌────────▼─────────┐
        │ PostgreSQL 16   │◄── pg_dump по расписанию ──►│ /data/files       │
        │ (одна БД,       │      (сервис backup)        │ (по организациям) │
        │  org_id в каждой│                             └──────────────────┘
        │  бизнес-таблице)│
        └────────────────┘
```

### Ключевые архитектурные решения

| Решение | Почему так | Альтернатива и почему нет |
|---|---|---|
| **Одна БД, логическое разделение по `organization_id`** + обязательная фильтрация через зависимость `OrgContext` во всех запросах + тесты изоляции | Сквозная отчётность по всем юрлицам фирмы, простые бэкапы и миграции, масштаб до сотен организаций | Отдельная БД на юрлицо — дорого в сопровождении (миграции × N), сложно строить общую панель. Schema-per-tenant — то же. Переход на PostgreSQL RLS возможен без изменения модели (колонка уже есть). |
| **Правила считают, AI только предлагает** | Суммы, даты, НДС, лимиты проверяются детерминированно и воспроизводимо; AI ошибается в арифметике | — |
| **Журнал аудита — append-only на уровне БД** (триггер запрещает UPDATE/DELETE) | Нельзя «тихо» подчистить историю даже с правами администратора приложения | Только прикладной запрет — обходится. |
| **Нет физического удаления документов** — только архивирование (`archived_at`, `archived_by`, причина) | Требование «не допускать бесследного удаления» | — |
| **Законодательная база — данные, а не код**: нормы и ставки в таблицах с датами действия и статусом проверки | Нормы меняются; обновление без релиза; каждая ставка имеет ссылку на норму; непроверенная норма помечается | Константы в коде — устаревают незаметно. |
| **Tesseract вместо PaddleOCR по умолчанию** | Пакеты Ubuntu, CPU, ~100 МБ, есть языки rus/uzb/uzb_cyrl; для печатных документов качество достаточно. Интерфейс `OcrEngine` позволяет подключить PaddleOCR | PaddleOCR — ~1–2 ГБ зависимостей, нет узбекского латинского из коробки. |
| **Ant Design** во фронтенде | Готовые таблицы, формы, загрузка файлов, русская локаль — профиль бухгалтерской системы | MUI/самописное — больше кода без выигрыша. |
| **Версионирование проверок** — каждый запуск проверки ЭСФ сохраняется отдельно (`verification_runs`), решения — отдельной таблицей | Видно, что было выявлено, что исправлено, кто и когда принял решение | Перезапись результата — теряется история. |

---

## 2. Технологический стек

| Слой | Технология |
|---|---|
| Backend | Python 3.12+, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2 |
| БД | PostgreSQL 16 (JSONB, триггеры, полнотекстовый/триграммный поиск) |
| Аутентификация | JWT (PyJWT), пароли — bcrypt; API-ключи внешних сервисов шифруются Fernet (ключ в переменной окружения) |
| Документы | pdfplumber (текстовый PDF), python-docx, openpyxl, pypdfium2 + Tesseract OCR |
| Сопоставление | rapidfuzz (нечёткое сравнение наименований), собственные нормализаторы |
| AI | Anthropic Messages API (через httpx), провайдер подключаемый; без ключа система работает на правилах |
| Отчёты | openpyxl (XLSX), reportlab + DejaVu (PDF с кириллицей) |
| Frontend | React 18, TypeScript, Vite, Ant Design 5, react-router, axios, dayjs |
| Развёртывание | Docker Compose: postgres, backend, frontend(nginx), backup |
| Тесты | pytest на реальном PostgreSQL |

---

## 3. Структура базы данных

Все бизнес-таблицы содержат `organization_id` (FK → organizations), `created_at`, `created_by`,
`updated_at`, и для документов — `archived_at`, `archived_by`, `archive_reason`.

### 3.1 Пользователи и организации
| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `organizations` | Юрлица (клиенты фирмы) | name, inn (уник.), address, vat_payer, tax_regime (general / simplified_vat / turnover), bank реквизиты |
| `users` | Пользователи | email (уник.), full_name, password_hash, is_superadmin, is_active |
| `memberships` | Доступ пользователя к организации и роль | user_id, organization_id, role (`chief_accountant`, `accountant`, `auditor`, `viewer`); уник.(user, org) |
| `api_credentials` | Ключи внешних сервисов | organization_id (NULL = глобальный), provider, encrypted_secret, label |
| `audit_log` | Журнал действий (append-only) | ts, user_id, organization_id, action, entity_type, entity_id, changes JSONB {поле: [старое, новое]}, ip, details |

### 3.2 Контрагенты и файлы
| Таблица | Поля |
|---|---|
| `counterparties` | inn (уник. в организации), name, address, phone, email, contact_person, bank_name, bank_mfo, bank_account, vat_payer, vat_reg_code, is_resident, country, status (`active`, `new`, `suspicious`, `liquidated`, `blocked`), notes |
| `stored_files` | original_name, mime, size, sha256 (уник. в организации — защита от повторной загрузки), storage_path, extracted_text, extraction_method (text/ocr), doc_type_guess |

### 3.3 Договорная часть
| Таблица | Поля |
|---|---|
| `contracts` | counterparty_id, direction (purchase/sale), number, date, subject, subject_type (services/goods/works/mixed), amount, currency, amount_type (`fixed`, `ceiling`, `no_amount`, `by_fact`), vat_included, valid_from, valid_to, auto_prolongation, payment_terms, payment_days, prepayment_percent, delivery_terms, acceptance_terms, liability_terms, special_terms, termination_terms, required_documents (JSONB), status, file_id, text, extracted (JSONB), analysis (JSONB) |
| `contract_clauses` | contract_id, number («4.2»), title, text, category (subject/price/payment/delivery/acceptance/liability/termination/term/other) |
| `contract_redactions` | contract_id, label, file_id, text — редакции для сравнения |
| `supplements` | contract_id, number, date, effective_from, new_amount, new_amount_type, new_valid_to, new_subject, new_payment_terms, new_payment_days, new_currency, other_changes (JSONB), text, file_id, status (active/cancelled) |
| `contract_term_changes` | contract_id, supplement_id, field, old_value, new_value, effective_from — история изменений условий |
| `specifications` / `specification_items` | contract_id, number, date, currency, total_amount, delivery_date / name, unit, quantity, price, amount, vat_rate |

### 3.4 Первичные документы, ЭСФ, платежи
| Таблица | Поля |
|---|---|
| `primary_documents` / `primary_document_items` | counterparty_id, contract_id, doc_type (`act_services`, `act_works`, `waybill`, `acceptance_act`, `other`), direction, number, date, amount_without_vat, vat_amount, total_amount, currency, signed / name, unit, quantity, price, amount, vat_rate, vat_amount |
| `invoices` / `invoice_items` | direction (in/out), counterparty_id, contract_id, seller_inn/name, buyer_inn/name, number, date, contract_number, contract_date (как указано в ЭСФ), external_id (ID Didox/soliq), esf_status (signed/unsigned/rejected/cancelled/unknown), kind (standard/corrective/additional), amount_without_vat, vat_amount, total_amount, currency, is_foreign, verification_status, decision_status / catalog_code (ИКПУ), name, unit, quantity, price, amount, vat_rate, vat_amount, total |
| `invoice_primary_links` | invoice_id ↔ primary_document_id (M:N), method (auto/manual), confirmed |
| `invoice_specification_links` | invoice_id ↔ specification_id (M:N) |
| `payments` | counterparty_id, contract_id, direction (outgoing/incoming), number, date, amount, currency, purpose, payer/payee account |
| `payment_allocations` | payment_id ↔ invoice_id, amount, method (auto/manual), confirmed — частичная оплата и одна платёжка на несколько ЭСФ; нераспределённый остаток = аванс |
| `exchange_rates` | currency, date, rate — курсы ЦБ (импорт/ввод) для валютных договоров |

### 3.5 Проверки и налоговый контроль
| Таблица | Поля |
|---|---|
| `verification_runs` | invoice_id, run_at, run_by, overall_status (green/yellow/orange/red), conclusion (текст), accounting_conclusion, tax_conclusion, context (JSONB: найденные документы и действующие условия на дату), ai_used |
| `verification_findings` | run_id, stage (1–6, 7 = налоги), code, severity (info/yellow/orange/red), title, description (что обнаружено), document_type, document_id, document_label, contract_clause, risk, action, legal_refs (JSONB: id норм), source (rule/ai), resolution_status (open/resolved/accepted), resolved_by, resolution_comment |
| `verification_decisions` | run_id, invoice_id, decision (`accept`, `accept_with_risk`, `reject`, `request_documents`), comment, decided_by, role |
| `legal_norms` | code, act_name, article, part, title, summary, source_url, effective_from/to, verification_status (`verified`, `secondary_source`, `needs_verification`), verified_by, verified_at |
| `tax_rates` | key (`vat_standard`, `vat_simplified`, `profit_tax`, `nonres_wht_other` …), value, effective_from/to, norm_id, verification_status |
| `import_batches` | source (didox_excel, esf_json, 1c_counterparties, 1c_contracts, 1c_osv, bank_statement), file_id, status, stats, errors |
| `osv_balances` | period, account, counterparty_inn, counterparty_name, opening/turnover/closing debit/credit — для сверки с 1С |

---

## 4. ER-диаграмма

```mermaid
erDiagram
    organizations ||--o{ memberships : "доступ"
    users ||--o{ memberships : "роль"
    organizations ||--o{ counterparties : ""
    organizations ||--o{ stored_files : ""
    organizations ||--o{ audit_log : ""
    counterparties ||--o{ contracts : ""
    contracts ||--o{ contract_clauses : "пункты"
    contracts ||--o{ contract_redactions : "редакции"
    contracts ||--o{ supplements : "доп. соглашения"
    supplements ||--o{ contract_term_changes : "изменения"
    contracts ||--o{ specifications : ""
    specifications ||--o{ specification_items : ""
    counterparties ||--o{ primary_documents : ""
    contracts ||--o{ primary_documents : ""
    primary_documents ||--o{ primary_document_items : ""
    counterparties ||--o{ invoices : ""
    contracts ||--o{ invoices : ""
    invoices ||--o{ invoice_items : ""
    invoices }o--o{ primary_documents : "invoice_primary_links"
    invoices }o--o{ specifications : "invoice_specification_links"
    counterparties ||--o{ payments : ""
    contracts ||--o{ payments : ""
    payments }o--o{ invoices : "payment_allocations"
    invoices ||--o{ verification_runs : ""
    verification_runs ||--o{ verification_findings : ""
    verification_runs ||--o{ verification_decisions : ""
    legal_norms ||--o{ tax_rates : "основание"
    stored_files ||--o{ contracts : "файл"
    stored_files ||--o{ invoices : "файл"
    stored_files ||--o{ primary_documents : "файл"
    organizations ||--o{ import_batches : ""
    organizations ||--o{ osv_balances : ""
```

Кардинальности, важные для бизнес-логики:
* договор → много актов, ЭСФ, платежей, спецификаций, доп. соглашений;
* ЭСФ ↔ акт — многие-ко-многим (одна ЭСФ на несколько актов и наоборот);
* платёж ↔ ЭСФ — многие-ко-многим с суммой (`payment_allocations`), остаток платежа — аванс;
* условия договора на дату = договор + все действующие доп. соглашения с `effective_from ≤ дата`, по порядку.

---

## 5. Структура папок

```
iacs/
├── docs/ARCHITECTURE.md        ← этот документ
├── docker-compose.yml
├── .env.example
├── deploy/                     nginx.conf, backup.sh
├── backend/
│   ├── Dockerfile, requirements.txt, alembic.ini
│   ├── alembic/versions/       миграции
│   ├── app/
│   │   ├── main.py             сборка приложения
│   │   ├── core/               config, db, security, deps (OrgContext, роли), audit
│   │   ├── models/             SQLAlchemy-модели
│   │   ├── api/                роутеры по разделам
│   │   ├── services/           бизнес-логика (см. раздел 1)
│   │   └── seed/               законодательная база, демо-данные
│   └── tests/                  pytest-сценарии
└── frontend/
    ├── Dockerfile, package.json, vite.config.ts
    └── src/  api/, components/, pages/, App.tsx
```

---

## 6. План разработки

| Этап | Содержание | Критерий готовности |
|---|---|---|
| 1 | Архитектура, БД, ER | этот документ |
| 2 | Backend + PostgreSQL + авторизация + организации/роли + аудит; Frontend-каркас | вход, переключение организаций, тест изоляции |
| 3 | Контрагенты, договоры (загрузка, извлечение, пункты, анализ рисков, редакции и сравнение), доп. соглашения, история условий | условия на дату учитывают доп. соглашения |
| 4 | Спецификации, акты, накладные, ЭСФ (JSON/Excel/PDF/ручной ввод), платежи, разнесение | частичные оплаты, одна платёжка → несколько ЭСФ |
| 5 | Автоконтроль: поиск, сопоставление, суммы, сроки, предмет, первичка, дубли, оплата | сквозной сценарий из ТЗ (п. 9) проходит |
| 6 | AI: классификация, извлечение, сопоставление предмета, противоречия, заключение | без ключа — система работает; с ключом — предложения со ссылками на пункт |
| 7 | Налоговый модуль: нормы, ставки, проверки НДС/расходов/нерезидентов/валюты | каждая находка с нормой и статусом её проверки |
| 8 | Тестирование: дубли, частичные оплаты, доп. соглашения, мультиорганизации, ошибки распознавания | pytest зелёный |
| 9 | Интеграции: импорт Didox/1С из файлов (сейчас), API Didox (после получения партнёрского доступа), сверка ОСВ | — |

---

## 7. Внешние сервисы и API

| Сервис | Для чего | Статус |
|---|---|---|
| Anthropic API (Claude) | Классификация, извлечение, анализ предмета, риски договора | Подключается ключом `ANTHROPIC_API_KEY` или через раздел «Настройки → API-ключи». Без ключа — правила. |
| Didox API | Получение ЭСФ, статусы подписания | Нужен партнёрский доступ Didox (договор, токен). До этого — импорт Excel-выгрузки и JSON ЭСФ из Didox. |
| my.soliq.uz / ГНК | Статус ЭСФ, сведения о плательщике НДС | Публичного API для интеграции без договора нет; импорт реестров из файлов. |
| 1С:Бухгалтерия для Узбекистана 8.3 | Контрагенты, договоры, ЭСФ, акты, ОСВ, сверка | Сейчас — Excel/CSV-выгрузки. Далее — OData-интерфейс 1С (только чтение) или EnterpriseData XML. |
| ЦБ РУз (cbu.uz) | Курсы валют | Импорт/ввод курсов; автоматическая загрузка — по согласованию сетевого доступа. |
| lex.uz | Тексты НК РУз и законов | Ссылки в законодательной базе; проверка норм — ответственным сотрудником (статус `verified`). |

---

## 8. Оценка сложности

| Блок | Сложность | Комментарий |
|---|---|---|
| Ядро (авторизация, организации, аудит, CRUD) | средняя | стандартно |
| Движок проверки ЭСФ | высокая | основная ценность; десятки правил, допуски, частные случаи (бессуммовые договоры, авансы, исправленные ЭСФ) |
| Извлечение из документов | высокая | качество зависит от сканов; правила + OCR + опционально AI, всегда с подтверждением пользователем |
| Налоговый модуль | высокая (методологически) | нормы требуют регулярной проверки специалистом |
| Интеграции 1С / Didox | средняя–высокая | зависит от доступа к API и формата выгрузок клиента |

Ориентировочно MVP, пригодный для ежедневной работы на реальных документах, — то, что реализовано в
этом репозитории; промышленная эксплуатация требует пилота на 2–3 клиентах для настройки правил
извлечения под реальные шаблоны договоров и проверки законодательной базы налоговым консультантом.
