import { Card, Col, Row, Statistic, Table, Empty } from "antd";
import { useNavigate } from "react-router-dom";
import { PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, StatusTag } from "../utils";
import { useAuth } from "../auth";

type D = Record<string, any>;

export default function Dashboard() {
  const { org } = useAuth();
  const nav = useNavigate();
  const { data } = useLoad<D>("/dashboard");
  const d = data || {};
  const cards: [string, string, string, string?][] = [
    ["counterparties", "Контрагенты", "/counterparties"],
    ["contracts_active", "Действующие договоры", "/contracts"],
    ["contracts_expired", "Договоры с истёкшим сроком", "/reports?r=expired_contracts", "#cf1322"],
    ["invoices_in", "Входящие ЭСФ", "/invoices"],
    ["invoices_checked", "Проверенные ЭСФ", "/invoices"],
    ["invoices_pending", "Ожидают проверки", "/verification", "#8c8c8c"],
    ["invoices_without_contract", "ЭСФ без договоров", "/invoices?no_contract=1", "#fa8c16"],
    ["invoices_with_discrepancies", "ЭСФ с расхождениями", "/invoices?status=yellow,orange,red", "#fa8c16"],
    ["awaiting_decision", "Ожидают решения бухгалтера", "/verification", "#1677ff"],
    ["tax_risks", "Налоговые риски", "/tax", "#cf1322"],
  ];
  return (
    <>
      <PageTitle title={`Главная · ${org?.name || ""}`} />
      <Row gutter={[16, 16]}>
        {cards.map(([k, t, href, color]) => (
          <Col key={k} xs={12} md={8} lg={6} xl={4}>
            <Card hoverable className="stat-card" onClick={() => nav(href)}>
              <Statistic title={t} value={d[k] ?? "—"} valueStyle={{ color: d[k] ? color : undefined }} />
            </Card>
          </Col>
        ))}
      </Row>
      <Card title="Проблемные ЭСФ (красный и оранжевый статус)" style={{ marginTop: 16 }}>
        {d.recent_problems?.length ? (
          <Table<any> size="small" rowKey="id" pagination={false} dataSource={d.recent_problems}
            onRow={(r) => ({ onClick: () => nav(`/invoices/${r.id}`), className: "clickable" })}
            columns={[
              { title: "ЭСФ", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` },
              { title: "Поставщик", dataIndex: "seller_name" },
              { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) },
              { title: "Статус", dataIndex: "verification_status", render: (s) => <StatusTag status={s} /> },
            ]} />
        ) : <Empty description="Проблемных ЭСФ нет" />}
      </Card>
    </>
  );
}
