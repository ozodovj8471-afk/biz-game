#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Google-таблица → real.json для офиса бухгалтерской компании.

Таблица (два листа, шаблоны — scripts/templates/*.csv):
  «Клиенты»  — Клиент | Бухгалтер | Абонплата | Оплачено | Долг | Дней долга | Статус | Дата начала | Риск
  «Отчёты»   — Клиент | Бухгалтер | Отчёт | Срок | Сдан

Названия колонок можно писать по-разному (см. ALIASES), порядок колонок не важен,
лишние колонки игнорируются. Только stdlib Python 3.

Откуда читать (scripts/.env):
  SHEET_ID=<id из ссылки docs.google.com/spreadsheets/d/<ID>/edit>
  CLIENTS_GID=<gid листа «Клиенты» из ссылки ...#gid=NNN>
  REPORTS_GID=<gid листа «Отчёты»>
или локальные файлы (для проверки):  CLIENTS_CSV=path.csv  REPORTS_CSV=path.csv

Куда писать:  SNAPSHOT_OUT (по умолчанию ../app/public/assets/data/real.json)
"""
import csv, io, json, os, re, sys, tempfile, urllib.request
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# ── .env ──────────────────────────────────────────────────────────────────────
def load_env():
    p = os.path.join(HERE, '.env')
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
load_env()

# ── колонки: допустимые варианты заголовков (без учёта регистра/пробелов) ─────
ALIASES = {
    'client':     ['клиент', 'компания', 'организация', 'наименование', 'контрагент', 'фирма'],
    'accountant': ['бухгалтер', 'ответственный', 'ведёт', 'ведет', 'исполнитель', 'сотрудник'],
    'fee':        ['абонплата', 'тариф', 'стоимость', 'сумма в месяц', 'оплата в месяц', 'ежемесячно'],
    'paid':       ['оплачено', 'оплата', 'поступило', 'оплачено в этом месяце'],
    'debt':       ['долг', 'задолженность', 'дебиторка', 'к оплате'],
    'debt_days':  ['дней долга', 'просрочка оплаты', 'дней', 'дней просрочки'],
    'status':     ['статус', 'состояние'],
    'start':      ['дата начала', 'с какого', 'начало', 'дата договора', 'договор с'],
    'risk':       ['риск', 'риск ухода', 'комментарий', 'проблема'],
    'report':     ['отчёт', 'отчет', 'вид отчёта', 'вид отчета', 'налог', 'форма'],
    'due':        ['срок', 'срок сдачи', 'дедлайн', 'до'],
    'done':       ['сдан', 'сдано', 'статус сдачи', 'дата сдачи', 'отправлен', 'готово'],
}

def norm(s):
    return re.sub(r'\s+', ' ', (s or '').strip().lower().replace('ё', 'е'))

def map_header(header):
    cols = {}
    for i, h in enumerate(header):
        nh = norm(h)
        for key, names in ALIASES.items():
            if key not in cols and nh in [norm(n) for n in names]:
                cols[key] = i
    return cols

def rows_of(text):
    reader = list(csv.reader(io.StringIO(text)))
    # заголовок — первая строка, где нашлись хотя бы 2 известные колонки
    for hi, row in enumerate(reader[:10]):
        cols = map_header(row)
        if len(cols) >= 2:
            out = []
            for r in reader[hi + 1:]:
                if not any(c.strip() for c in r):
                    continue
                out.append({k: (r[i].strip() if i < len(r) else '') for k, i in cols.items()})
            return out, cols
    return [], {}

# ── разбор значений ───────────────────────────────────────────────────────────
def num(s):
    if not s:
        return 0.0
    s = re.sub(r'[^\d,.\-]', '', s.replace(' ', ''))
    if s.count(',') == 1 and s.count('.') == 0:
        s = s.replace(',', '.')
    else:
        s = s.replace(',', '')
    try:
        return float(s)
    except ValueError:
        return 0.0

def parse_date(s):
    s = (s or '').strip()
    for fmt in ('%d.%m.%Y', '%d.%m.%y', '%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None

YES = {'да', 'yes', 'true', 'истина', '+', '✓', '✔', 'v', 'сдан', 'сдано', 'сдана', 'готово', 'отправлен', '1', 'x', 'х'}
def is_done(s):
    s = norm(s)
    return bool(s) and (s in YES or parse_date(s) is not None or s.startswith('сдан'))

def first_name(full):
    t = (full or '').split()
    return t[0] if t else ''

# ── сотрудники из app/src/config/business.ts (единый источник) ────────────────
def load_staff():
    p = os.path.join(HERE, '..', 'app', 'src', 'config', 'business.ts')
    try:
        src = open(p, encoding='utf-8').read()
    except OSError:
        return []
    return [{'name': n, 'role': r, 'title': t} for n, r, t in
            re.findall(r"\{\s*name:\s*'([^']*)',\s*role:\s*'([^']*)',\s*title:\s*'([^']*)'\s*\}", src)]

def match_staff(name, staff):
    """«Наташа», «Наталья Иванова», «наташа» → сотрудник из конфига (по имени, без регистра)."""
    n = norm(name)
    if not n:
        return None
    for test in (lambda sn: n == sn, lambda sn: n.split()[0] == sn.split()[0], lambda sn: sn in n.split()):
        for s in staff:
            if test(norm(s['name'])):
                return s['name']
    return name.strip()

# ── загрузка CSV ──────────────────────────────────────────────────────────────
def fetch(kind):
    path = os.environ.get(f'{kind}_CSV')
    if path:
        return open(path, encoding='utf-8-sig').read()
    sid, gid = os.environ.get('SHEET_ID'), os.environ.get(f'{kind}_GID')
    if not sid or gid is None:
        return ''
    url = f'https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid={gid}'
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read().decode('utf-8-sig')

# ── сборка снапшота ───────────────────────────────────────────────────────────
MONTHS = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек']

def build(today=None):
    today = today or date.today()
    staff_cfg = load_staff()
    clients, ccols = rows_of(fetch('CLIENTS'))
    reports, rcols = rows_of(fetch('REPORTS'))
    if not clients and not reports:
        raise SystemExit('Нет данных: проверьте SHEET_ID/CLIENTS_GID/REPORTS_GID (или CLIENTS_CSV/REPORTS_CSV) в scripts/.env')

    LOST = ('ушел', 'ушёл', 'расторг', 'закрыт', 'архив', 'неактив')
    active = []
    lost = new = 0
    for c in clients:
        st = norm(c.get('status', ''))
        start = parse_date(c.get('start', ''))
        if any(w in st for w in LOST):
            lost += 1
            continue
        if (start and start.year == today.year and start.month == today.month) or st.startswith('нов'):
            new += 1
        c['acc'] = match_staff(c.get('accountant', ''), staff_cfg)
        active.append(c)

    # сотрудники: все из конфига + все, кто встретился в таблице
    names = [s['name'] for s in staff_cfg]
    for c in active:
        if c['acc'] and c['acc'] not in names:
            names.append(c['acc'])
    for r in reports:
        r['acc'] = match_staff(r.get('accountant', ''), staff_cfg) or ''
        if r['acc'] and r['acc'] not in names:
            names.append(r['acc'])
    cfg = {s['name']: s for s in staff_cfg}
    st = {n: {'name': n, 'role': cfg.get(n, {}).get('role', 'accountant'), 'title': cfg.get(n, {}).get('title', 'Бухгалтер'),
              'clients': 0, 'reportsDue': 0, 'reportsDone': 0, 'overdue': 0, 'fees': 0, 'requests': 0} for n in names}

    for c in active:
        if c['acc'] in st:
            st[c['acc']]['clients'] += 1
            st[c['acc']]['fees'] += round(num(c.get('fee')))

    # отчёты: месяц = срок в текущем месяце; просрочка = срок прошёл, не сдан
    month_due = month_done = overdue_total = 0
    groups = {}
    events = []
    for r in reports:
        due = parse_date(r.get('due', ''))
        done = is_done(r.get('done', ''))
        acc = st.get(r['acc'])
        if due and due.year == today.year and due.month == today.month:
            month_due += 1
            month_done += done
            if acc:
                acc['reportsDue'] += 1
                acc['reportsDone'] += done
        if due and due < today and not done:
            overdue_total += 1
            if acc:
                acc['overdue'] += 1
        if due and today - timedelta(days=3) <= due <= today + timedelta(days=45):
            key = (due.isoformat(), r.get('report') or 'Отчёт')
            g = groups.setdefault(key, {'date': key[0], 'title': key[1], 'total': 0, 'done': 0})
            g['total'] += 1
            g['done'] += done
        dd = parse_date(r.get('done', ''))
        if done and (dd is None or (today - dd).days <= 7):
            events.append({'type': 'report', 'staff': r['acc'] or None,
                           'text': f"{r.get('report') or 'Отчёт'} · {r.get('client') or ''} — сдан".strip()})

    billed = sum(round(num(c.get('fee'))) for c in active)
    has_paid = 'paid' in ccols
    paid = sum(round(num(c.get('paid'))) for c in active) if has_paid else None
    debtors = sorted([
        {'client': c.get('client') or '—', 'amount': round(num(c.get('debt'))),
         'days': int(num(c.get('debt_days'))), 'accountant': c['acc']}
        for c in active if num(c.get('debt')) > 0], key=lambda d: -d['amount'])
    at_risk = [{'client': c.get('client') or '—', 'reason': c.get('risk'), 'fee': round(num(c.get('fee'))), 'accountant': c['acc']}
               for c in active if (c.get('risk') or '').strip()]
    if has_paid:
        for c in active:
            if num(c.get('paid')) > 0:
                events.append({'type': 'payment', 'text': f"Оплата от {c.get('client')}", 'amount': round(num(c.get('paid')))})
    for c in active:
        sd = parse_date(c.get('start', ''))
        if sd and (today - sd).days <= 31 and sd <= today:
            events.append({'type': 'client_new', 'text': f"Новый договор: {c.get('client')}", 'amount': round(num(c.get('fee')))})

    snap = {
        'asOf': today.strftime('%d.%m.%Y'),
        'generatedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'source': 'Google-таблица',
        'kpi': {
            'clientsActive': len(active), 'clientsNew': new, 'clientsLost': lost,
            'billedMonth': billed,
            'reportsDue': month_due, 'reportsDone': month_done, 'reportsOverdue': overdue_total,
        },
        'staff': list(st.values()),
        'deadlines': sorted(groups.values(), key=lambda g: g['date']),
        'events': events[-30:],
    }
    if has_paid:
        snap['kpi']['paidMonth'] = paid
        snap['income'] = [{'label': MONTHS[today.month - 1], 'billed': billed, 'paid': paid}]
    if 'debt' in ccols:
        snap['debtors'] = debtors
    if 'risk' in ccols:
        snap['atRisk'] = at_risk
    if os.environ.get('MONTHLY_PLAN'):
        snap['kpi']['planMonth'] = round(num(os.environ['MONTHLY_PLAN']))
    return snap

def main():
    out = os.environ.get('SNAPSHOT_OUT') or os.path.join(HERE, '..', 'app', 'public', 'assets', 'data', 'real.json')
    snap = build()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(out), suffix='.tmp')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, out)  # атомарно: игра никогда не читает полузаписанный файл
    k = snap['kpi']
    print(f"OK {out}: клиентов {k['clientsActive']}, абонплата {k['billedMonth']:,}, "
          f"отчёты {k['reportsDone']}/{k['reportsDue']}, просрочено {k['reportsOverdue']}".replace(',', ' '), file=sys.stderr)

if __name__ == '__main__':
    main()
