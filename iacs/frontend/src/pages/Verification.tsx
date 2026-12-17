import { useState } from "react";
import { Alert, Badge, Button, Space, Table, Tabs, Tag, Tooltip, Typography, message } from "antd";
import { SafetyCertificateOutlined } from "@ant-design/icons";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, showErr } from "../api";
import { PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, SeverityTag, StatusTag } from "../utils";
import { useAuth } from "../auth";

const READINESS: Record<string, { color: string; label: string }> = {
  check_first: { color: "default", label: "сначала проверить" },
  critical: { color: "red", label: "критические расхождения" },
  issues: { color: "orange", label: "есть замечания" },
  ready: { color: "green", label: "можно подписывать" },
};

export default function Verification() {
  const nav = useNavigate();
  const { can } = useAuth();
  const [sp, setSp] = useSearchParams();
  const { data, loading, reload } = useLoad<any[]>("/verification/queue");
  const sign = useLoad<any>("/verification/awaiting-signature");
  const [busy, setBusy] = useState(false);
  const s = sign.data || {};
  const recheck = (r: any) => r.needs_recheck && <Tooltip title={r.recheck_reason}><Tag color="gold">перепроверить</Tag></Tooltip>;
  return (
    <>
      <PageTitle title="Проверка документов" extra={can("write") && (
        <Button type="primary" loading={busy} icon={<SafetyCertificateOutlined />} onClick={async () => {
          setBusy(true);
          try { const r = (await api.post("/invoices/verify-pending")).data; message.success(`Проверено: ${r.checked}`); reload(); sign.reload(); } catch (e) { showErr(e); } finally { setBusy(false); }
        }}>Проверить новые и изменённые</Button>)} />
      <Tabs activeKey={sp.get("tab") || "queue"} onChange={(k) => setSp(k === "queue" ? {} : { tab: k })} items={[
        { key: "queue", label: "Ожидают решения", children: (
          <>
            <Alert style={{ marginBottom: 12 }} type="info" showIcon
              message="Очередь: входящие ЭСФ без решения бухгалтера. Сначала — критические (красные и оранжевые). Откройте ЭСФ, изучите заключение и зафиксируйте решение." />
            <Table<any> rowKey="id" loading={loading} dataSource={data || []} onRow={(r) => ({ onClick: () => nav(`/invoices/${r.id}`), className: "clickable" })}
              columns={[
                { title: "Статус", dataIndex: "verification_status", width: 190, render: (st, r) => <><StatusTag status={st} />{recheck(r)}</> },
                { title: "ЭСФ", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` },
                { title: "Поставщик", render: (_, r) => `${r.seller_name || ""} (${r.seller_inn})` },
                { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) },
              ]} />
          </>) },
        { key: "sign", label: <Space size={4}>Ожидают подписи в Didox<Badge count={s.rows?.length || 0} color="#d48806" /></Space>, children: (
          <>
            <Alert style={{ marginBottom: 12 }} type="info" showIcon
              message={<>Входящие ЭСФ со статусом «не подписан». НДС по ним — {fmtMoney(s.vat_total)} — к зачёту не принимается, пока ЭСФ не подписана.</>}
              description={<>Готовность к подписанию — вывод проверки по договору, первичным документам, суммам и ценам. Налоговые последствия (например, упрощённый НДС у поставщика)
                и сроки нашей оплаты подписание не блокируют и показаны в заключении. Подписывает или отклоняет бухгалтер в Didox/my.soliq.uz — система этого не делает.
                После подписания загрузите свежий реестр или архив Didox в разделе <Link to="/imports">Импорт</Link>: статус обновится, ЭСФ будет перепроверена.</>} />
            <Table<any> rowKey="id" loading={sign.loading} dataSource={s.rows || []} pagination={false}
              columns={[
                { title: "Готовность", width: 200, render: (_, r) => <><Tag color={READINESS[r.readiness].color}>{READINESS[r.readiness].label}</Tag>{recheck(r)}
                  <div style={{ fontSize: 12, color: "#888" }}>{r.readiness_text}</div></> },
                { title: "ЭСФ", width: 190, render: (_, r) => <><Link to={`/invoices/${r.id}`}>№ {r.number} от {fmtDate(r.date)}</Link>
                  {r.days_waiting != null && <div style={{ fontSize: 12, color: "#888" }}>с даты ЭСФ прошло дн.: {r.days_waiting}</div>}</> },
                { title: "Поставщик", render: (_, r) => <>{r.seller_name}<div style={{ fontSize: 12, color: "#888" }}>ИНН {r.seller_inn}</div>
                  <div style={{ fontSize: 12 }}>{r.contract_label ? `договор ${r.contract_label}` : <Typography.Text type="warning">договор не найден в базе</Typography.Text>}</div></> },
                { title: "Сумма / НДС", align: "right", width: 150, render: (_, r) => <>{fmtMoney(r.total_amount)}<div style={{ fontSize: 12, color: "#888" }}>НДС {fmtMoney(r.vat_amount)}</div></> },
                { title: "Что мешает подписанию", render: (_, r) => <>{[...r.issues, ...r.notes].map((x: any, k: number) => <div key={k} style={{ marginBottom: 4 }}>
                  <SeverityTag s={x.severity} /> {x.title}{x.action && <div style={{ fontSize: 12, color: "#888" }}>{x.action}</div>}</div>)}
                  {!r.issues.length && !r.notes.length && r.readiness === "ready" && <Typography.Text type="success">замечаний по операции нет</Typography.Text>}</> },
              ]} />
          </>) },
      ]} />
    </>
  );
}
