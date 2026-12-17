import { DatePicker } from "antd";
import dayjs, { Dayjs } from "dayjs";
import { toIso } from "../utils";

export type Period = [Dayjs, Dayjs] | null;

const now = () => dayjs();
const PRESETS: { label: string; value: () => [Dayjs, Dayjs] }[] = [
  { label: "Этот месяц", value: () => [now().startOf("month"), now().endOf("month")] },
  { label: "Прошлый месяц", value: () => [now().subtract(1, "month").startOf("month"), now().subtract(1, "month").endOf("month")] },
  { label: "Этот квартал", value: () => { const s = now().month(Math.floor(now().month() / 3) * 3).startOf("month"); return [s, s.add(2, "month").endOf("month")]; } },
  { label: "Этот год", value: () => [now().startOf("year"), now().endOf("year")] },
];

/** Параметры запроса для периода: отбор по дате ЭСФ. Пустой период — все ЭСФ. */
export const periodParams = (p: Period) => (p ? { date_from: toIso(p[0]), date_to: toIso(p[1]) } : {});

export function PeriodPicker({ value, onChange }: { value: Period; onChange: (p: Period) => void }) {
  return (
    <DatePicker.RangePicker value={value} format="DD.MM.YYYY" allowClear placeholder={["ЭСФ с", "по"]}
      presets={PRESETS.map((p) => ({ label: p.label, value: p.value() }))}
      onChange={(v) => onChange(v && v[0] && v[1] ? [v[0], v[1]] : null)} />
  );
}
