// Форматирование денег/чисел в валюте из настроек бизнеса.
import { BUSINESS } from '../config/business';

const CUR = BUSINESS.currency;
const fix = (n: number, d: number) => n.toFixed(d).replace(/\.0+$/, '').replace('.', ',');

/** Полная сумма: «250,4 млн сум», «1,25 млрд сум», «850 000 сум». */
export const money = (n: number | null | undefined) => {
  if (n == null) return '—';
  const a = Math.abs(n);
  if (a >= 1e9) return fix(n / 1e9, 2) + ' млрд ' + CUR;
  if (a >= 1e6) return fix(n / 1e6, 1) + ' млн ' + CUR;
  return Math.round(n).toLocaleString('ru-RU') + ' ' + CUR;
};

/** Короткая сумма для чипов/таблиц: «250м», «1,3млрд», «850к». */
export const kmoney = (n: number | null | undefined) => {
  if (n == null) return '—';
  const a = Math.abs(n);
  if (a >= 1e9) return fix(n / 1e9, 1) + 'млрд';
  if (a >= 1e6) return fix(n / 1e6, a >= 1e8 ? 0 : 1) + 'м';
  return Math.round(n / 1000) + 'к';
};

export const num = (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString('ru-RU'));

// русское склонение: plural(1,'клиент','клиента','клиентов')
export const plural = (n: number, one: string, few: string, many: string) => {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
};

export const pct = (a: number, b: number) => (b > 0 ? Math.round((a / b) * 100) : 0);
