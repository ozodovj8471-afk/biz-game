// Модель дашборда бухгалтерской аутсорсинговой компании.
// Источник — assets/data/real.json (снапшот из учётной системы, см. scripts/README.md).
// Каждый блок, которого нет в снапшоте, заполняется ДЕМО-данными и помечается «демо»,
// чтобы собственник всегда видел, где реальные цифры, а где пример.
import { type OwnerTask, type Priority } from './Briefing';
import { BUSINESS, STAFF, DEADLINES, DEMO_FEES, type StaffRole } from '../config/business';
import { money, num, pct, plural } from './format';

// ── типы ──────────────────────────────────────────────────────────────────────
export interface StaffStat {
  name: string;
  role: StaffRole;
  title: string;
  clients: number;     // клиентов на ведении
  reportsDue: number;  // отчётов к сдаче в этом месяце
  reportsDone: number; // уже сдано
  overdue: number;     // просрочено
  fees: number;        // абонплата его клиентов в месяц
  requests: number;    // открытых запросов клиентов
}
export interface Deadline { date: string; title: string; total: number; done: number }
export interface Debtor { client: string; amount: number; days: number; accountant?: string }
export interface RiskClient { client: string; reason: string; fee: number; accountant?: string }
export interface IncomePoint { label: string; billed: number; paid: number }
export type BizEventType = 'report' | 'payment' | 'client_new' | 'docs' | 'request';
export interface BizEvent { type: BizEventType; text: string; staff?: string; amount?: number }

export interface DashModel {
  company: string;
  tagline: string;
  day: number;
  asOf: string;
  source: string;
  live: boolean;  // real.json загружен и содержит реальные KPI
  fresh: boolean; // снапшот сегодняшний
  generatedAt: string;
  money: { billed: number | null; paid: number | null; plan: number | null; forecast: number | null; series: IncomePoint[]; real: boolean };
  clients: { active: number | null; new: number | null; lost: number | null; avgFee: number | null; real: boolean };
  debts: { total: number | null; count: number | null; list: Debtor[]; real: boolean };
  reports: { due: number | null; done: number | null; overdue: number | null; real: boolean };
  deadlines: { list: Deadline[]; real: boolean };
  requests: { open: number | null; overdue: number | null; real: boolean };
  staff: { list: StaffStat[]; real: boolean };
  risk: { list: RiskClient[]; real: boolean };
  events: BizEvent[];
  tasks: { today: OwnerTask[] };
}

// Формат real.json (все поля необязательны — чего нет, то будет «демо»).
export interface Snapshot {
  asOf?: string;          // 'дд.мм.гггг'
  generatedAt?: string;   // ISO
  source?: string;
  company?: string;
  kpi?: {
    clientsActive?: number; clientsNew?: number; clientsLost?: number;
    billedMonth?: number; paidMonth?: number; planMonth?: number | null;
    reportsDue?: number; reportsDone?: number; reportsOverdue?: number;
    requestsOpen?: number; requestsOverdue?: number;
  };
  income?: IncomePoint[];
  staff?: Partial<StaffStat>[];
  deadlines?: Deadline[];
  debtors?: Debtor[];
  atRisk?: RiskClient[];
  events?: BizEvent[];
  tasks?: OwnerTask[];
}

/** «Фамилия Имя Отчество» → «Имя»; одиночные имена — как есть. */
export function firstName(full: string): string {
  const t = (full || '').trim().split(/\s+/);
  if (t.length < 2) return t[0] || '';
  // «Имя Отчество» (Инна Анатольевна) — оставляем как есть
  if (t.length === 2 && /(вна|вич|ична|кызы|угли|оглы)$/i.test(t[1])) return full.trim();
  if (/^\d+$/.test(t[1])) return full;
  return t[1];
}

/** Сотрудники, которые ведут клиентов (у них есть отчёты и загрузка). */
export const isDoer = (r: StaffRole) => r === 'accountant' || r === 'chief' || r === 'payroll';

// ── демо-данные (стабильные в течение дня: сид от даты) ───────────────────────
function rng(seedStr: string) {
  let h = 2166136261;
  for (let i = 0; i < seedStr.length; i++) h = Math.imul(h ^ seedStr.charCodeAt(i), 16777619);
  return () => {
    h += 0x6d2b79f5;
    let t = h;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const CLIENT_NAMES = [
  'ООО «Шарк Трейд»', 'ЧП «Нур Сервис»', 'ООО «Алока Логистик»', 'ИП Каримов', 'ООО «Зарафшан Агро»', 'ООО «Тошкент Билд»',
  'ЧП «Самарканд Текстиль»', 'ООО «Медикал Плюс»', 'ООО «Гранд Стройсервис»', 'ИП Юсупова', 'ООО «Фарм Дистрибьюшн»',
  'ООО «Ипак Йули Тур»', 'ЧП «Бахор»', 'ООО «Digital Hub»', 'ООО «Навруз Фуд»', 'ИП Ахмедов', 'ООО «Euro Mebel»',
  'ООО «Кафе Чайхана №1»', 'ЧП «Сармат Авто»', 'ООО «Эко Пак»', 'ООО «Лидер Энерго»', 'ИП Рахимова',
];

function demoData(today: Date) {
  const r = rng(today.toDateString());
  const ri = (a: number, b: number) => Math.floor(a + r() * (b - a + 1));
  const pick = <T,>(a: T[]) => a[Math.floor(r() * a.length)];
  const dom = today.getDate();
  const dim = new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate();
  const monthProgress = Math.min(1, dom / 25); // основная сдача — до ~25 числа

  const doers = STAFF.filter((s) => isDoer(s.role));
  const accCount = Math.max(1, STAFF.filter((s) => s.role === 'accountant').length);
  const perAcc = DEMO_FEES.clients / accCount;
  const staff: StaffStat[] = STAFF.map((s) => {
    if (!isDoer(s.role)) return { name: s.name, role: s.role, title: s.title, clients: 0, reportsDue: 0, reportsDone: 0, overdue: 0, fees: 0, requests: 0 };
    const clients = s.role === 'accountant' ? Math.max(4, Math.round(perAcc * (0.7 + r() * 0.6)))
      : s.role === 'chief' ? ri(4, 7) : Math.round(DEMO_FEES.clients * 0.6); // зарплатчик считает зарплату большинству
    const reportsDue = s.role === 'payroll' ? clients : Math.round(clients * (1.8 + r() * 0.8));
    const reportsDone = Math.min(reportsDue, Math.round(reportsDue * Math.min(1, monthProgress * (0.75 + r() * 0.35))));
    const overdue = r() < 0.15 ? ri(1, 2) : 0;
    const avgFee = (DEMO_FEES.min + DEMO_FEES.max) / 2;
    const fees = s.role === 'payroll' ? 0 : Math.round(clients * avgFee * (0.8 + r() * 0.4) / 100000) * 100000;
    return { name: s.name, role: s.role, title: s.title, clients, reportsDue, reportsDone, overdue, fees, requests: ri(0, 6) };
  });
  // одного бухгалтера делаем заметно перегруженным — чтобы было что показать
  const accs = staff.filter((s) => s.role === 'accountant');
  if (accs.length) { const o = accs[ri(0, accs.length - 1)]; o.clients = Math.round(perAcc * 1.5); o.overdue = Math.max(o.overdue, 2); }

  const active = accs.reduce((a, s) => a + s.clients, 0) + (staff.find((s) => s.role === 'chief')?.clients ?? 0);
  const billed = staff.reduce((a, s) => a + s.fees, 0);
  const paid = Math.round(billed * (0.55 + 0.4 * (dom / dim)) / 100000) * 100000;

  const MONTHS = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек'];
  const income: IncomePoint[] = Array.from({ length: 6 }, (_, i) => {
    const d = new Date(today.getFullYear(), today.getMonth() - 5 + i, 1);
    const growth = 0.86 + i * 0.028;
    const b = i === 5 ? billed : Math.round(billed * growth * (0.97 + r() * 0.06) / 100000) * 100000;
    const p = i === 5 ? paid : Math.round(b * (0.88 + r() * 0.1) / 100000) * 100000;
    return { label: MONTHS[d.getMonth()], billed: b, paid: p };
  });

  // ближайшие дедлайны из календаря
  const deadlines: Deadline[] = DEADLINES.map((d) => {
    let dt = new Date(today.getFullYear(), today.getMonth(), d.day);
    if (dt < new Date(today.getFullYear(), today.getMonth(), dom)) dt = new Date(today.getFullYear(), today.getMonth() + 1, d.day);
    const total = Math.round(active * d.share);
    const daysLeft = Math.round((dt.getTime() - today.getTime()) / 86400000);
    const ready = Math.max(0.05, Math.min(0.97, 1 - daysLeft / 22 + (r() - 0.5) * 0.15));
    return { date: dt.toISOString().slice(0, 10), title: d.title, total, done: Math.round(total * ready) };
  }).sort((a, b) => a.date.localeCompare(b.date));

  const used = new Set<string>();
  const uniqClient = () => { let c = pick(CLIENT_NAMES); for (let k = 0; k < 6 && used.has(c); k++) c = pick(CLIENT_NAMES); used.add(c); return c; };
  const accName = () => pick(accs.length ? accs : staff).name;
  const debtors: Debtor[] = Array.from({ length: ri(5, 8) }, () => ({
    client: uniqClient(), amount: ri(3, 18) * 1_000_000, days: pick([12, 20, 35, 47, 64, 95]), accountant: accName(),
  })).sort((a, b) => b.amount - a.amount);
  const atRisk: RiskClient[] = [
    { client: uniqClient(), reason: 'не платит 2 месяца и не выходит на связь', fee: 3_500_000, accountant: accName() },
    { client: uniqClient(), reason: 'жалоба на задержку ответа по запросу', fee: 2_800_000, accountant: accName() },
    { client: uniqClient(), reason: 'запросил КП у другой фирмы', fee: 5_000_000, accountant: accName() },
  ].slice(0, ri(1, 3));

  const pickDoer = () => pick(doers);
  const events: BizEvent[] = [];
  for (let i = 0; i < 14; i++) {
    const kind = pick<BizEventType>(['report', 'report', 'report', 'payment', 'payment', 'docs', 'request', 'client_new']);
    const c = pick(CLIENT_NAMES);
    const s = pickDoer();
    if (kind === 'report') events.push({ type: 'report', staff: s.name, text: `${pick(DEADLINES).title} · ${c} — сдан` });
    else if (kind === 'payment') { const a = ri(15, 60) * 100_000; events.push({ type: 'payment', amount: a, text: `Оплата от ${c}` }); }
    else if (kind === 'docs') events.push({ type: 'docs', text: `${c} принёс первичку за месяц` });
    else if (kind === 'request') events.push({ type: 'request', staff: s.name, text: `Ответ на запрос ${c}` });
    else events.push({ type: 'client_new', amount: ri(20, 50) * 100_000, text: `Новый договор: ${c}` });
  }

  return {
    kpi: {
      clientsActive: active, clientsNew: ri(1, 4), clientsLost: ri(0, 2),
      billedMonth: billed, paidMonth: paid, planMonth: Math.round(billed * 1.08 / 1e6) * 1e6,
      reportsDue: staff.reduce((a, s) => a + s.reportsDue, 0),
      reportsDone: staff.reduce((a, s) => a + s.reportsDone, 0),
      reportsOverdue: staff.reduce((a, s) => a + s.overdue, 0),
      requestsOpen: staff.reduce((a, s) => a + s.requests, 0), requestsOverdue: ri(0, 5),
    },
    income, staff, deadlines, debtors, atRisk, events,
  };
}

// ── брифинг собственника ──────────────────────────────────────────────────────
function ownerBrief(m: Omit<DashModel, 'tasks'>, src: (real: boolean) => string): OwnerTask[] {
  const out: OwnerTask[] = [];
  const idxOf = (name?: string) => (name ? m.staff.list.findIndex((s) => s.name === name) : -1);
  const today = new Date();

  // ⏰ ближайший дедлайн с низкой готовностью
  const near = m.deadlines.list.find((d) => {
    const days = (new Date(d.date).getTime() - today.getTime()) / 86400000;
    return days >= -1 && days <= 10 && d.total > 0 && d.done / d.total < 0.75;
  });
  if (near) {
    const days = Math.max(0, Math.ceil((new Date(near.date).getTime() - today.getTime()) / 86400000));
    out.push({
      id: 'deadline', priority: days <= 5 ? 'high' : 'med', icon: '⏰',
      title: `${near.title}: готово ${near.done}/${near.total}`,
      detail: `До срока ${days} ${plural(days, 'день', 'дня', 'дней')}. Осталось сдать ${near.total - near.done} ${plural(near.total - near.done, 'отчёт', 'отчёта', 'отчётов')} — без контроля будут штрафы клиентам.`,
      action: 'Проверить на планёрке, кто не успевает, перераспределить',
      agent: 'Геннадий', source: src(m.deadlines.real),
    });
  }

  // 🔥 просрочка у конкретного бухгалтера
  const worst = [...m.staff.list].filter((s) => s.overdue > 0).sort((a, b) => b.overdue - a.overdue)[0];
  if (worst) {
    out.push({
      id: 'overdue', priority: 'high', icon: '🔥',
      title: `Просрочка: ${firstName(worst.name)} — ${worst.overdue}`,
      detail: `${worst.overdue} ${plural(worst.overdue, 'отчёт просрочен', 'отчёта просрочено', 'отчётов просрочено')}. Всего по команде просрочено: ${num(m.reports.overdue)}. Риск штрафа и претензии клиента.`,
      action: 'Сдать сегодня; главбуху — проверить причину',
      managerIndex: idxOf(worst.name), agent: 'Геннадий', source: src(m.staff.real),
    });
  }

  // 💰 дебиторка
  if (m.debts.total != null && m.debts.total > 0) {
    const top = m.debts.list[0];
    const old = m.debts.list.filter((d) => d.days > 30).length;
    out.push({
      id: 'debt', priority: old > 0 ? 'high' : 'med', icon: '💰',
      title: `Долги клиентов: ${money(m.debts.total)}`,
      detail: `${num(m.debts.count)} ${plural(m.debts.count ?? 0, 'клиент должен', 'клиента должны', 'клиентов должны')} за обслуживание${old ? `, у ${old} — больше 30 дней` : ''}.${top ? ` Крупнейший — ${top.client}: ${money(top.amount)}, ${top.days} дн.` : ''}`,
      action: 'Напомнить об оплате; при 60+ дн. — приостановить обслуживание',
      agent: 'Алёша', source: src(m.debts.real),
    });
  }

  // ⚖️ перегруз бухгалтера
  const accs = m.staff.list.filter((s) => s.role === 'accountant');
  if (accs.length >= 2) {
    const avg = accs.reduce((a, s) => a + s.clients, 0) / accs.length;
    const heavy = [...accs].sort((a, b) => b.clients - a.clients)[0];
    const light = [...accs].sort((a, b) => a.clients - b.clients)[0];
    if (heavy.clients > avg * 1.25) {
      out.push({
        id: 'load', priority: 'med', icon: '⚖️',
        title: `Перегруз: ${firstName(heavy.name)} — ${heavy.clients} клиентов`,
        detail: `В среднем по команде ${Math.round(avg)} клиентов на бухгалтера. У ${firstName(light.name)} — ${light.clients}. Перегруз = ошибки и просрочки.`,
        action: `Передать 2–3 клиента ${firstName(light.name)}`,
        managerIndex: idxOf(heavy.name), agent: 'Геннадий', source: src(m.staff.real),
      });
    }
  }

  // 🤝 клиенты под риском ухода
  if (m.risk.list.length) {
    const r = m.risk.list[0];
    out.push({
      id: 'risk', priority: 'med', icon: '🤝',
      title: `Риск ухода: ${m.risk.list.length} ${plural(m.risk.list.length, 'клиент', 'клиента', 'клиентов')}`,
      detail: `${r.client} — ${r.reason}${r.fee ? ` (абонплата ${money(r.fee)}/мес)` : ''}.`,
      action: 'Позвонить лично руководителю клиента',
      managerIndex: idxOf(r.accountant), agent: 'Степаныч', source: src(m.risk.real),
    });
  }

  // 📨 просроченные запросы клиентов
  if (m.requests.overdue != null && m.requests.overdue > 0) {
    out.push({
      id: 'requests', priority: 'med', icon: '📨',
      title: `Запросы без ответа: ${m.requests.overdue}`,
      detail: `Из ${num(m.requests.open)} открытых запросов ${m.requests.overdue} висят дольше суток. Скорость ответа — главная причина ухода клиентов.`,
      action: 'Ввести правило: ответ клиенту в течение 4 часов',
      agent: 'Степаныч', source: src(m.requests.real),
    });
  }

  // 📉 сбор оплат
  if (m.money.billed && m.money.paid != null) {
    const p = pct(m.money.paid, m.money.billed);
    if (p < 80) out.push({
      id: 'collect', priority: 'low', icon: '📉',
      title: `Собрано ${p}% абонплаты`,
      detail: `Выставлено ${money(m.money.billed)}, поступило ${money(m.money.paid)}. Не дособрано ${money(m.money.billed - m.money.paid)}.`,
      action: 'Разослать счета/напоминания тем, кто не оплатил',
      agent: 'Жорик', source: src(m.money.real),
    });
  }

  // 🎉 новые клиенты
  if (m.clients.new) {
    out.push({
      id: 'new', priority: 'low', icon: '🎉',
      title: `Новых клиентов в месяце: ${m.clients.new}`,
      detail: `Проверьте, что у новых клиентов назначен бухгалтер, получены доступы (ЭЦП, банк-клиент) и сданы остатки.`,
      action: 'Проконтролировать онбординг новых клиентов',
      source: src(m.clients.real),
    });
  }
  return out;
}

// ── сборка модели ─────────────────────────────────────────────────────────────
export function buildModel(snap: Snapshot): DashModel {
  const now = new Date();
  const demo = demoData(now);
  const live = snap.kpi != null && (snap.kpi.clientsActive != null || snap.kpi.billedMonth != null);
  const k = snap.kpi ?? {};
  const has = (v: unknown) => v != null;
  const pickN = (v: number | null | undefined, d: number | null | undefined) => (v != null ? v : d ?? null);

  // сотрудники: из снапшота (если есть) иначе — из настроек + демо-цифры
  const staffReal = !!snap.staff?.length;
  const staffList: StaffStat[] = staffReal
    ? snap.staff!.map((s, i) => ({
        name: s.name ?? STAFF[i]?.name ?? `Сотрудник ${i + 1}`,
        role: (s.role ?? STAFF.find((x) => x.name === s.name)?.role ?? 'accountant') as StaffRole,
        title: s.title ?? STAFF.find((x) => x.name === s.name)?.title ?? 'Бухгалтер',
        clients: s.clients ?? 0, reportsDue: s.reportsDue ?? 0, reportsDone: s.reportsDone ?? 0,
        overdue: s.overdue ?? 0, fees: s.fees ?? 0, requests: s.requests ?? 0,
      }))
    : demo.staff;

  const billedReal = has(k.billedMonth);
  const billed = pickN(k.billedMonth, demo.kpi.billedMonth);
  const paid = pickN(k.paidMonth, billedReal ? null : demo.kpi.paidMonth);
  const plan = k.planMonth !== undefined ? k.planMonth : billedReal ? null : demo.kpi.planMonth;
  // абонплата выставляется на весь месяц → прогноз поступлений = выставлено × типичный % сбора
  const forecast = billed != null ? Math.round(billed * 0.95) : null;
  const clientsReal = has(k.clientsActive);
  const active = pickN(k.clientsActive, demo.kpi.clientsActive);

  const debtsReal = !!snap.debtors;
  const debtList = debtsReal ? [...snap.debtors!].sort((a, b) => b.amount - a.amount) : demo.debtors;
  const reportsReal = has(k.reportsDue);
  const requestsReal = has(k.requestsOpen);

  const base: Omit<DashModel, 'tasks'> = {
    company: snap.company ?? BUSINESS.company,
    tagline: BUSINESS.tagline,
    day: Math.max(1, Math.round((now.getTime() - new Date(BUSINESS.launchDate).getTime()) / 86400000)),
    asOf: snap.asOf ?? '',
    source: snap.source ?? BUSINESS.dataSourceLabel,
    live,
    fresh: !!snap.asOf && snap.asOf === now.toLocaleDateString('ru-RU'),
    generatedAt: snap.generatedAt ?? '',
    money: {
      billed, paid, plan: plan ?? null, forecast,
      series: snap.income?.length ? snap.income : demo.income,
      real: billedReal,
    },
    clients: {
      active, new: pickN(k.clientsNew, clientsReal ? null : demo.kpi.clientsNew),
      lost: pickN(k.clientsLost, clientsReal ? null : demo.kpi.clientsLost),
      avgFee: billed != null && active ? Math.round(billed / active) : null,
      real: clientsReal,
    },
    debts: { total: debtList.reduce((a, d) => a + d.amount, 0), count: debtList.length, list: debtList, real: debtsReal },
    reports: reportsReal
      ? { due: k.reportsDue ?? null, done: k.reportsDone ?? null, overdue: k.reportsOverdue ?? null, real: true }
      : staffReal
        ? { due: staffList.reduce((a, s) => a + s.reportsDue, 0), done: staffList.reduce((a, s) => a + s.reportsDone, 0), overdue: staffList.reduce((a, s) => a + s.overdue, 0), real: true }
        : { due: demo.kpi.reportsDue, done: demo.kpi.reportsDone, overdue: demo.kpi.reportsOverdue, real: false },
    deadlines: { list: snap.deadlines?.length ? [...snap.deadlines].sort((a, b) => a.date.localeCompare(b.date)) : demo.deadlines, real: !!snap.deadlines?.length },
    requests: requestsReal
      ? { open: k.requestsOpen ?? null, overdue: k.requestsOverdue ?? null, real: true }
      : { open: demo.kpi.requestsOpen, overdue: demo.kpi.requestsOverdue, real: false },
    staff: { list: staffList, real: staffReal },
    risk: { list: snap.atRisk ?? demo.atRisk, real: !!snap.atRisk },
    events: snap.events?.length ? snap.events : demo.events,
  };

  const label = BUSINESS.dataSourceLabel;
  const src = (real: boolean) => (real ? label : 'демо');
  const rank: Record<Priority, number> = { high: 0, med: 1, low: 2 };
  const tasks = [...(snap.tasks?.map((t) => ({ ...t, source: t.source ?? label })) ?? []), ...ownerBrief(base, src)]
    .sort((a, b) => rank[a.priority] - rank[b.priority]);
  return { ...base, tasks: { today: tasks } };
}
