import { AgentCard } from '../agent/shell';
import { firstName } from '../data/Dashboard';

AgentCard({
  id: 'gennady',
  name: 'Геннадий',
  role: 'контроль сроков и загрузки',
  iconName: 'users',
  assets: 'assets/agent/gennady/',
  idleFrames: 8,
  presets: ['Что горит по срокам?', 'Кто перегружен?', 'У кого просрочки?', 'Кому передать клиентов?'],
  stats: (m) => {
    const accs = m.staff.list.filter((x) => x.role === 'accountant');
    const heavy = [...accs].sort((a, b) => b.clients - a.clients)[0];
    const next = m.deadlines.list.find((d) => new Date(d.date).getTime() >= Date.now() - 86400000);
    return [
      { k: 'Специализация', v: 'Сроки отчётности и загрузка команды' },
      { k: 'Ближайший срок', v: next ? `${next.title} · ${next.done}/${next.total}` : '—', tone: 'warn' },
      { k: 'Просрочено', v: m.reports.overdue != null ? String(m.reports.overdue) : '—', tone: m.reports.overdue ? 'warn' : 'good' },
      { k: 'Самый загруженный', v: heavy ? `${firstName(heavy.name)} · ${heavy.clients} клиентов` : '—' },
    ];
  },
  skills: [
    { icon: 'chart', label: 'календарь сдачи' },
    { icon: 'users', label: 'загрузка бухгалтеров' },
    { icon: 'ghost', label: 'находит просрочки' },
    { icon: 'scale', label: 'перераспределение' },
  ],
  next: { href: './agent-stepanych.html', label: 'Степаныч' },
});
