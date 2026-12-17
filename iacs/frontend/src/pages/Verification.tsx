import { useState } from "react";
import { Alert, Button, Table, Tag, Tooltip, message } from "antd";
import { SafetyCertificateOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { api, showErr } from "../api";
import { PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, StatusTag } from "../utils";
import { useAuth } from "../auth";

export default function Verification() {
  const nav = useNavigate();
  const { can } = useAuth();
  const { data, loading, reload } = useLoad<any[]>("/verification/queue");
  const [busy, setBusy] = useState(false);
  return (
    <>
      <PageTitle title="Проверка документов" extra={can("write") && (
        <Button type="primary" loading={busy} icon={<SafetyCertificateOutlined />} onClick={async () => {
          setBusy(true);
          try { const r = (await api.post("/invoices/verify-pending")).data; message.success(`Проверено: ${r.checked}`); reload(); } catch (e) { showErr(e); } finally { setBusy(false); }
        }}>Проверить новые и изменённые</Button>)} />
      <Alert style={{ marginBottom: 12 }} type="info" showIcon
        message="Очередь: входящие ЭСФ без решения бухгалтера. Сначала — критические (красные и оранжевые). Откройте ЭСФ, изучите заключение и зафиксируйте решение." />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []} onRow={(r) => ({ onClick: () => nav(`/invoices/${r.id}`), className: "clickable" })}
        columns={[
          { title: "Статус", dataIndex: "verification_status", width: 190, render: (s, r) => <><StatusTag status={s} />{r.needs_recheck && <Tooltip title={r.recheck_reason}><Tag color="gold">перепроверить</Tag></Tooltip>}</> },
          { title: "ЭСФ", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` },
          { title: "Поставщик", render: (_, r) => `${r.seller_name || ""} (${r.seller_inn})` },
          { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) },
        ]} />
    </>
  );
}
