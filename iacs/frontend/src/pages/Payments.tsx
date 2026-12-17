import { useState } from "react";
import { Alert, Button, Checkbox, Col, DatePicker, Drawer, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, message } from "antd";
import { PlusOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { Link, useSearchParams } from "react-router-dom";
import { api, showErr } from "../api";
import { ArchiveButton, PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, toIso } from "../utils";
import { useAuth } from "../auth";

function PaymentDrawer({ id, onClose, onChanged }: { id: number | null; onClose: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const { data, reload } = useLoad<any>(id ? `/payments/${id}` : null);
  const p = data?.payment;
  const { data: invoices } = useLoad<any[]>(p?.counterparty_id ? "/invoices" : null, { counterparty_id: p?.counterparty_id, direction: p?.direction === "outgoing" ? "in" : "out" });
  const [form] = Form.useForm();
  const refresh = () => { reload(); onChanged(); };
  return (
    <Drawer open={!!id} onClose={onClose} width={820} title={p ? `Платёж № ${p.number || "б/н"} от ${fmtDate(p.date)} · ${fmtMoney(p.amount)}` : ""}>
      {p && (
        <>
          <Alert type={data.allocated >= p.amount ? "success" : "info"} message={`Разнесено ${fmtMoney(data.allocated)} из ${fmtMoney(p.amount)}; остаток ${fmtMoney(p.amount - data.allocated)}`} style={{ marginBottom: 12 }} />
          <p><b>Назначение:</b> {p.purpose}</p>
          <Table<any> size="small" rowKey="id" pagination={false} dataSource={data.allocations}
            columns={[{ title: "ЭСФ", render: (_, a) => <Link to={`/invoices/${a.invoice_id}`}>{a.invoice_label}</Link> }, { title: "Сумма", dataIndex: "amount", render: (v) => fmtMoney(v) },
              { title: "Способ", dataIndex: "method", render: (m) => (m === "auto" ? "автоматически" : "вручную") },
              { title: "Статус", dataIndex: "confirmed", render: (c) => (c ? <Tag color="green">подтверждено</Tag> : <Tag color="gold">предложено</Tag>) },
              { title: "", render: (_, a) => can("write") && <Space>
                {!a.confirmed && <a onClick={async () => { try { await api.post(`/allocations/${a.id}/confirm`); refresh(); } catch (e) { showErr(e); } }}>подтвердить</a>}
                <a onClick={async () => { try { await api.delete(`/allocations/${a.id}`); refresh(); } catch (e) { showErr(e); } }}>убрать</a></Space> }]} />
          {can("write") && !p.archived_at && (
            <Form form={form} layout="inline" style={{ marginTop: 16 }} onFinish={async (v) => {
              try { await api.post("/allocations", { payment_id: p.id, ...v }); message.success("Разнесено"); form.resetFields(); refresh(); } catch (e) { showErr(e); }
            }}>
              <Form.Item name="invoice_id" rules={[{ required: true, message: "ЭСФ" }]}>
                <Select style={{ width: 380 }} placeholder="ЭСФ контрагента" showSearch optionFilterProp="label"
                  options={(invoices || []).map((i) => ({ value: i.id, label: `№ ${i.number} от ${fmtDate(i.date)} · ${fmtMoney(i.total_amount)} · оплачено ${fmtMoney(i.paid)}` }))} />
              </Form.Item>
              <Form.Item name="amount" rules={[{ required: true, message: "сумма" }]}><InputNumber placeholder="Сумма" min={0.01} style={{ width: 160 }} /></Form.Item>
              <Button type="primary" htmlType="submit">Разнести</Button>
            </Form>
          )}
        </>
      )}
    </Drawer>
  );
}

export default function Payments() {
  const { can } = useAuth();
  const [sp] = useSearchParams();
  const [filters, setFilters] = useState<any>({});
  const { data, loading, reload } = useLoad<any[]>("/payments", filters);
  const [open, setOpen] = useState(false);
  const [drawer, setDrawer] = useState<number | null>(Number(sp.get("id")) || null);
  const [form] = Form.useForm();
  return (
    <>
      <PageTitle title="Платежи" extra={<>
        <Input.Search placeholder="Номер, назначение, ИНН" allowClear onSearch={(q) => setFilters({ ...filters, q: q || undefined })} style={{ width: 260 }} />
        <Checkbox onChange={(e) => setFilters({ ...filters, unallocated: e.target.checked || undefined })}>Только неразнесённые</Checkbox>
        {can("write") && <Button icon={<ThunderboltOutlined />} onClick={async () => {
          try { const r = (await api.post("/allocations/auto", {})).data; message.info(`Предложено разнесений: ${r.proposed} на ${fmtMoney(r.amount)}. Подтвердите их в карточках платежей.`, 8); reload(); } catch (e) { showErr(e); }
        }}>Автоматическое разнесение</Button>}
        {can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>Добавить платёж</Button>}
      </>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []} onRow={(r) => ({ onClick: () => setDrawer(r.id), className: "clickable" })}
        columns={[
          { title: "Платёж", render: (_, r) => <><b>№ {r.number || "б/н"}</b> от {fmtDate(r.date)}</> },
          { title: "Направление", dataIndex: "direction", render: (d) => (d === "outgoing" ? <Tag color="red">списание</Tag> : <Tag color="green">поступление</Tag>) },
          { title: "Контрагент", render: (_, r) => <>{r.counterparty_title}<div style={{ fontSize: 12, color: "#888" }}>{r.counterparty_inn}</div></> },
          { title: "Сумма", dataIndex: "amount", align: "right", render: (v, r) => fmtMoney(v, r.currency) },
          { title: "Не разнесено", dataIndex: "unallocated", align: "right", render: (v) => (v > 0 ? <b>{fmtMoney(v)}</b> : "—") },
          { title: "Назначение", dataIndex: "purpose", ellipsis: true },
          { title: "", render: (_, r) => can("archive") && <span onClick={(e) => e.stopPropagation()}><ArchiveButton url={`/payments/${r.id}/archive`} onDone={reload} /></span> },
        ]} />
      <PaymentDrawer id={drawer} onClose={() => setDrawer(null)} onChanged={reload} />
      <Modal title="Платёж" open={open} destroyOnHidden onCancel={() => setOpen(false)} onOk={() => form.submit()} okText="Сохранить" width={720}>
        <Form form={form} layout="vertical" initialValues={{ direction: "outgoing", currency: "UZS" }} onFinish={async (v) => {
          try { await api.post("/payments", { ...v, date: toIso(v.date) }); message.success("Сохранено"); setOpen(false); reload(); } catch (e) { showErr(e); }
        }}>
          <Row gutter={12}>
            <Col span={8}><Form.Item name="direction" label="Направление"><Select options={[{ value: "outgoing", label: "Списание (оплата поставщику)" }, { value: "incoming", label: "Поступление" }]} /></Form.Item></Col>
            <Col span={8}><Form.Item name="number" label="Номер п/п"><Input /></Form.Item></Col>
            <Col span={8}><Form.Item name="date" label="Дата" rules={[{ required: true }]}><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="counterparty_inn" label="ИНН контрагента"><Input /></Form.Item></Col>
            <Col span={8}><Form.Item name="amount" label="Сумма" rules={[{ required: true }]}><InputNumber min={0.01} style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB"].map((v) => ({ value: v }))} /></Form.Item></Col>
            <Col span={24}><Form.Item name="purpose" label="Назначение платежа"><Input.TextArea rows={2} /></Form.Item></Col>
          </Row>
        </Form>
      </Modal>
    </>
  );
}
