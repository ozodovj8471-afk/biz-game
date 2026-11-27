import { AgentCard, rub, num } from '../agent/shell';

AgentCard({
  id: 'stepanych',
  name: 'Степаныч',
  role: 'удержание клиентов',
  iconName: 'phone',
  assets: 'assets/agent/stepanych/',
  idleFrames: 8,
  presets: ['Кто может уйти?', 'Кто должен больше всех?', 'Сколько запросов без ответа?', 'Как собираем оплату?'],
  stats: (m) => [
    { k: 'Специализация', v: 'Удержание клиентов и дебиторка' },
    { k: 'Под риском ухода', v: num(m.risk.list.length), tone: m.risk.list.length ? 'warn' : 'good' },
    { k: 'Долги клиентов', v: m.debts.total ? `${num(m.debts.count)} · ${rub(m.debts.total)}` : '—', tone: 'warn' },
    { k: 'Клиентов на обслуживании', v: num(m.clients.active) },
  ],
  skills: [
    { icon: 'search', label: 'видит риск ухода' },
    { icon: 'phone', label: 'ставит звонки' },
    { icon: 'coin', label: 'собирает долги' },
    { icon: 'users', label: 'история клиента' },
  ],
  next: { href: './agent-gennady.html', label: 'Геннадий' },
});
