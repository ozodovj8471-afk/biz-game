# Данные из Google-таблицы (United Trust)

```
Google-таблица ──(cron, каждые 30 мин)──> sheets_snapshot.py ──> real.json ──> офис (опрос раз в 5 мин)
```

## 1. Таблица: два листа
Шаблоны — `scripts/templates/Клиенты.csv` и `scripts/templates/Отчёты.csv`
(в Google Таблицах: Файл → Импортировать → Загрузить → «Вставить новый лист»).

**Лист «Клиенты»** — одна строка = один клиент:

| Колонка | Пример | Зачем |
|---|---|---|
| Клиент | ООО «Пример» | название |
| Бухгалтер | Наташа | кто ведёт (имя как в `app/src/config/business.ts`) |
| Абонплата | 3500000 | сумма в месяц |
| Оплачено | 3500000 | оплачено за текущий месяц |
| Долг | 4000000 | сколько должен |
| Дней долга | 47 | сколько дней долг |
| Статус | активен / новый / ушёл | ушедшие не считаются |
| Дата начала | 05.11.2026 | новые клиенты месяца |
| Риск | не платит 2 месяца | если заполнено — клиент «под риском ухода» |

**Лист «Отчёты»** — одна строка = один отчёт одного клиента:

| Колонка | Пример |
|---|---|
| Клиент | ООО «Пример» |
| Бухгалтер | Наташа |
| Отчёт | НДС |
| Срок | 20.12.2026 |
| Сдан | да / + / дата сдачи / пусто |

Обязательны только «Клиент» и «Бухгалтер»; остальные колонки — по возможности. Порядок колонок
не важен, лишние колонки игнорируются, названия можно писать вариантами
(«Ответственный» вместо «Бухгалтер», «Дедлайн» вместо «Срок» — см. `ALIASES` в скрипте).

## 2. Доступ к таблице
Скрипт скачивает листы как CSV по ссылке, поэтому у таблицы должен быть доступ
**«Все, у кого есть ссылка — читатель»**.
⚠ Тогда данные клиентов может прочитать любой, кто узнает ссылку. Безопаснее сделать
**отдельную таблицу-выгрузку** только с нужными колонками (через `IMPORTRANGE` из основной)
и открыть по ссылке только её, а ссылку никому не пересылать.

## 3. Настройка и запуск
```bash
cd scripts
cp .env.sheets.example .env   # вписать SHEET_ID и gid листов
python3 sheets_snapshot.py    # → app/public/assets/data/real.json
```
Проверка без Google (на шаблонах):
```bash
CLIENTS_CSV=templates/Клиенты.csv REPORTS_CSV=templates/Отчёты.csv python3 sheets_snapshot.py
```
На сервере — каждые 30 минут (cron):
```
*/30 * * * * cd /opt/biz-game/scripts && SNAPSHOT_OUT=/opt/biz-game/app/dist/assets/data/real.json /usr/bin/python3 sheets_snapshot.py >> /var/log/biz-snapshot.log 2>&1
```

Что не нашлось в таблице (например, запросы клиентов), панель показывает как «демо».

---

# Live-связь дашборда с 1С

Пайплайн (без MCP, работает на проде сам):

```
1С OData ──(cron / systemd timer, каждые 30 мин)──> build_snapshot.py
        ──> real.json  ──(nginx отдаёт статикой)──>  игра опрашивает каждые 5 мин (no-store)
```

`build_snapshot.py` ходит в 1С **только на чтение**, агрегирует и атомарно перезаписывает
`real.json`. Никаких секретов в коде/репозитории — логин в `scripts/.env`.
Зависимостей нет (чистый Python 3 stdlib).

## Что попадает в real.json (реальное из 1С)
- `kpi.revenueMonth` — выручка за месяц (сумма `СуммаДокумента` по `Document_ЗаказКлиента`)
- `kpi.ordersMonth`, `kpi.ordersToday`, `kpi.clients`
- `managers[]` — топ-5 менеджеров (имя из `Catalog_Пользователи`, заказы, выручка)
- `revenue7[]` — выручка по дням за 7 дней (график «Выручка»)
- `tasks[]` — задачи, посчитанные от реальных цифр

> Дебиторка пока демо: баланс долга по клиентам тянется из регистра расчётов
> (`AccumulationRegister_РасчётыСКлиентами…`) — добавим, когда выверим запрос остатков.

## Деплой на сервер (Ubuntu)

```bash
# 1) код на сервер
sudo mkdir -p /opt/biz-game && sudo chown $USER /opt/biz-game
rsync -a ./ /opt/biz-game/        # или git clone

# 2) сборка фронта
cd /opt/biz-game/app && npm ci && npm run build      # -> app/dist

# 3) креды 1С (НЕ в git)
cd /opt/biz-game/scripts
cp .env.example .env && nano .env                    # вписать ODATA_PASS
chmod 600 .env

# 4) первый прогон вручную (проверка)
SNAPSHOT_OUT=/opt/biz-game/app/dist/assets/data/real.json python3 build_snapshot.py

# 5) расписание — вариант A: systemd timer
sudo cp deploy/biz-snapshot.service deploy/biz-snapshot.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now biz-snapshot.timer
systemctl list-timers | grep biz-snapshot

#    вариант B: cron (вместо systemd)
# crontab -e:
# */30 * * * * cd /opt/biz-game/scripts && /usr/bin/python3 build_snapshot.py >> /var/log/biz-snapshot.log 2>&1
```

nginx отдаёт `root /opt/biz-game/app/dist;`. Игра грузит `assets/data/real.json`
(который cron перезаписывает) и сама опрашивает его раз в 5 минут — данные обновляются
без перезагрузки страницы.

## Безопасность
- `scripts/.env` — `chmod 600`, в `.gitignore`. Пароль 1С не коммитить.
- Заведите для интеграции **отдельного пользователя 1С только на чтение** OData; периодически меняйте пароль.
