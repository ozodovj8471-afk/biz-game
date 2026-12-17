import { Tag, Tooltip } from "antd";
import dayjs from "dayjs";

export const fmtMoney = (v: number | null | undefined, cur?: string) =>
  v === null || v === undefined
    ? "—"
    : new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v) + (cur && cur !== "UZS" ? ` ${cur}` : "");

export const fmtDate = (v?: string | null) => (v ? dayjs(v).format("DD.MM.YYYY") : "—");
export const fmtDateTime = (v?: string | null) => (v ? dayjs(v).format("DD.MM.YYYY HH:mm") : "—");
export const toIso = (d: any) => (d ? dayjs(d).format("YYYY-MM-DD") : null);

export const STATUS_COLORS: Record<string, string> = {
  green: "#389e0d",
  yellow: "#d4b106",
  orange: "#fa8c16",
  red: "#cf1322",
  pending: "#8c8c8c",
  info: "#1677ff",
};
export const STATUS_TITLES: Record<string, string> = {
  green: "ЗЕЛЁНЫЙ",
  yellow: "ЖЁЛТЫЙ",
  orange: "ОРАНЖЕВЫЙ",
  red: "КРАСНЫЙ",
  pending: "Не проверена",
  info: "Информация",
};
export const SEVERITY_TITLES: Record<string, string> = {
  red: "Критично",
  orange: "Требует решения",
  yellow: "Замечание",
  info: "Информация",
};

export function StatusTag({ status, title }: { status?: string | null; title?: string }) {
  if (!status) return <Tag>—</Tag>;
  return (
    <Tag color={STATUS_COLORS[status] || "default"} style={{ fontWeight: 600 }}>
      {title || STATUS_TITLES[status] || status}
    </Tag>
  );
}

export function SeverityTag({ s }: { s: string }) {
  return <Tag color={STATUS_COLORS[s]}>{SEVERITY_TITLES[s] || s}</Tag>;
}

export function NormStatus({ s }: { s?: string }) {
  if (s === "verified") return <Tag color="green">проверена</Tag>;
  if (s === "secondary_source")
    return (
      <Tooltip title="Подтверждена вторичным источником — требует сверки с официальным текстом на lex.uz">
        <Tag color="gold">вторичный источник</Tag>
      </Tooltip>
    );
  return <Tag color="red">требует проверки</Tag>;
}

export const CONTRACT_STATUSES: Record<string, string> = { draft: "Проект", active: "Действует", terminated: "Расторгнут" };
export const RESOLUTIONS: Record<string, string> = { open: "Открыто", resolved: "Устранено", accepted: "Риск принят" };
export const DIRECTIONS: Record<string, string> = { purchase: "Закупка (мы покупатель)", sale: "Продажа (мы продавец)" };
