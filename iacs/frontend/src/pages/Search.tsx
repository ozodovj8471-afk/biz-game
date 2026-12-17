import { Card, Empty, List, Space } from "antd";
import { Link, useSearchParams } from "react-router-dom";
import { PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, StatusTag } from "../utils";

export default function SearchPage() {
  const [sp] = useSearchParams();
  const q = sp.get("q") || "";
  const { data, loading } = useLoad<any>("/search", { q });
  const d = data || {};
  const empty = !loading && data && !["counterparties", "contracts", "invoices", "payments"].some((k) => d[k]?.length);
  return (
    <>
      <PageTitle title={`Поиск: «${q}»`} />
      {empty && <Empty description="Ничего не найдено в базе" />}
      <Space direction="vertical" style={{ width: "100%" }}>
        {!!d.counterparties?.length && (
          <Card title="Контрагенты" size="small"><List dataSource={d.counterparties} renderItem={(c: any) => (
            <List.Item><Link to={`/counterparties/${c.id}`}>{c.name}</Link> · ИНН {c.inn}{c.archived && " (архив)"}</List.Item>)} /></Card>
        )}
        {!!d.contracts?.length && (
          <Card title="Договоры" size="small"><List dataSource={d.contracts} renderItem={(c: any) => (
            <List.Item><Link to={`/contracts/${c.id}`}>№ {c.number} от {fmtDate(c.date)}</Link> · {c.counterparty} · {fmtMoney(c.amount)}</List.Item>)} /></Card>
        )}
        {!!d.invoices?.length && (
          <Card title="ЭСФ" size="small"><List dataSource={d.invoices} renderItem={(i: any) => (
            <List.Item><Link to={`/invoices/${i.id}`}>№ {i.number} от {fmtDate(i.date)}</Link> · {i.seller_name} · {fmtMoney(i.total_amount)} <StatusTag status={i.verification_status} /></List.Item>)} /></Card>
        )}
        {!!d.payments?.length && (
          <Card title="Платежи" size="small"><List dataSource={d.payments} renderItem={(p: any) => (
            <List.Item><Link to={`/payments?id=${p.id}`}>№ {p.number || "б/н"} от {fmtDate(p.date)}</Link> · {fmtMoney(p.amount)} · {p.purpose}</List.Item>)} /></Card>
        )}
      </Space>
    </>
  );
}
