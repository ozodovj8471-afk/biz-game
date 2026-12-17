import { useState } from "react";
import { Alert, Button, Modal, Space, Table, Typography } from "antd";
import { AuditOutlined, FileExcelOutlined, FilePdfOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { download } from "../api";
import { useLoad } from "./common";
import { Period, PeriodPicker, periodParams } from "./PeriodPicker";
import { fmtDate, fmtMoney } from "../utils";

const money = (v: number) => (v ? fmtMoney(v) : "");
const split = (v: number) => (v > 0 ? [v, 0] : [0, -v]);

/** Акт сверки взаиморасчётов с контрагентом за период: просмотр и выгрузка в Excel/PDF. */
export default function ReconciliationAct({ cid }: { cid: number }) {
  const [open, setOpen] = useState(false);
  const [period, setPeriod] = useState<Period>([dayjs().startOf("year"), dayjs().subtract(1, "month").endOf("month")]);
  const params = periodParams(period);
  const { data: a, loading } = useLoad<any>(open ? `/counterparties/${cid}/reconciliation-act` : null, params);
  const url = `/counterparties/${cid}/reconciliation-act`;
  const [od, oc] = split(a?.opening || 0);
  const [cd, cc] = split(a?.closing || 0);
  const rows = a ? [{ key: "o", document: "Сальдо начальное", debit: od, credit: oc, bold: true },
    ...a.rows.map((r: any, i: number) => ({ key: i, ...r })),
    { key: "t", document: "Обороты за период", debit: a.turnover_debit, credit: a.turnover_credit, bold: true },
    { key: "c", document: "Сальдо конечное", debit: cd, credit: cc, bold: true }] : [];
  return (
    <>
      <Button icon={<AuditOutlined />} onClick={() => setOpen(true)}>Акт сверки</Button>
      <Modal open={open} onCancel={() => setOpen(false)} footer={null} width={900} title={a?.title || "Акт сверки взаимных расчётов"}>
        <Space wrap style={{ marginBottom: 12 }}>
          <PeriodPicker value={period} onChange={setPeriod} />
          <Button icon={<FileExcelOutlined />} disabled={!a} onClick={() => download(url, { ...params, format: "xlsx" }, "akt_sverki.xlsx")}>Excel</Button>
          <Button icon={<FilePdfOutlined />} disabled={!a} onClick={() => download(url, { ...params, format: "pdf" }, "akt_sverki.pdf")}>PDF</Button>
        </Space>
        {a?.warnings?.map((w: string) => <Alert key={w} type="warning" showIcon message={w} style={{ marginBottom: 8 }} />)}
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          Дебет — долг контрагента перед нами растёт (наши отгрузки, наши оплаты ему); кредит — растёт наш долг (его поставки, его оплаты нам).
          Колонки контрагента в Excel/PDF остаются пустыми — их заполняет контрагент. {a?.basis}
        </Typography.Paragraph>
        <Table size="small" loading={loading} pagination={false} dataSource={rows} scroll={{ y: 420 }}
          columns={[
            { title: "Дата", dataIndex: "date", width: 100, render: (v: string) => (v ? fmtDate(v) : "") },
            { title: "Документ", dataIndex: "document", render: (v, r: any) => (r.bold ? <b>{v}</b> : v) },
            { title: "Дебет", dataIndex: "debit", align: "right", width: 150, render: money },
            { title: "Кредит", dataIndex: "credit", align: "right", width: 150, render: money },
          ]} />
        {a && <Typography.Paragraph strong style={{ marginTop: 12 }}>{a.result}</Typography.Paragraph>}
      </Modal>
    </>
  );
}
