import { useState } from "react";
import { Button, Card, Checkbox, Col, Form, Input, Modal, Row, Select, Space, Statistic, Table, Tabs, Tag, Timeline, Typography, message } from "antd";
import { PlusOutlined, EditOutlined } from "@ant-design/icons";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, showErr } from "../api";
import { ArchiveButton, KV, PageTitle, useLoad } from "../components/common";
import { CONTRACT_STATUSES, fmtDate, fmtDateTime, fmtMoney, RESOLUTIONS, SeverityTag, StatusTag } from "../utils";
import { useAuth } from "../auth";
import ReconciliationAct from "../components/ReconciliationAct";

export const CP_STATUSES: Record<string, [string, string]> = {
  active: ["Действующий", "green"], new: ["Новый (требует проверки)", "blue"], suspicious: ["Подозрительный", "orange"],
  liquidated: ["Ликвидирован", "red"], blocked: ["Заблокирован", "red"],
};

export function CounterpartyForm({ open, initial, onClose, onSaved }: { open: boolean; initial?: any; onClose: () => void; onSaved: (cp: any) => void }) {
  const [form] = Form.useForm();
  return (
    <Modal title={initial?.id ? "Редактирование контрагента" : "Новый контрагент"} open={open} width={720} destroyOnHidden
      onCancel={onClose} onOk={() => form.submit()} okText="Сохранить">
      <Form form={form} layout="vertical" initialValues={{ is_resident: true, country: "Узбекистан", status: "active", ...initial }}
        onFinish={async (v) => {
          try {
            const r = initial?.id ? await api.put(`/counterparties/${initial.id}`, v) : await api.post("/counterparties", v);
            message.success("Сохранено"); onSaved(r.data);
          } catch (e) { showErr(e); }
        }}>
        <Row gutter={12}>
          <Col span={16}><Form.Item name="name" label="Наименование" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="inn" label="ИНН / ПИНФЛ" tooltip="9 цифр для юрлица, 14 — ПИНФЛ"><Input /></Form.Item></Col>
          <Col span={24}><Form.Item name="address" label="Адрес"><Input /></Form.Item></Col>
          <Col span={10}><Form.Item name="bank_account" label="Расчётный счёт"><Input /></Form.Item></Col>
          <Col span={4}><Form.Item name="bank_mfo" label="МФО"><Input /></Form.Item></Col>
          <Col span={10}><Form.Item name="bank_name" label="Банк"><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="vat_reg_code" label="Рег. код плательщика НДС"><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="vat_payer" label="Плательщик НДС">
            <Select allowClear placeholder="не известно" options={[{ value: true, label: "Да" }, { value: false, label: "Нет" }]} /></Form.Item></Col>
          <Col span={8}><Form.Item name="status" label="Статус"><Select options={Object.entries(CP_STATUSES).map(([k, [t]]) => ({ value: k, label: t }))} /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_resident" valuePropName="checked"><Checkbox>Резидент Узбекистана</Checkbox></Form.Item></Col>
          <Col span={8}><Form.Item name="country" label="Страна"><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="contact_person" label="Контактное лицо"><Input /></Form.Item></Col>
          <Col span={12}><Form.Item name="phone" label="Телефон"><Input /></Form.Item></Col>
          <Col span={12}><Form.Item name="email" label="Email"><Input /></Form.Item></Col>
          <Col span={24}><Form.Item name="notes" label="Примечания"><Input.TextArea rows={2} /></Form.Item></Col>
        </Row>
      </Form>
    </Modal>
  );
}

export function Counterparties() {
  const nav = useNavigate();
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [archived, setArchived] = useState(false);
  const [open, setOpen] = useState(false);
  const { data, loading, reload } = useLoad<any[]>("/counterparties", { q: q || undefined, archived });
  return (
    <>
      <PageTitle title="Контрагенты" extra={<>
        <Input.Search placeholder="ИНН или наименование" allowClear onSearch={setQ} style={{ width: 280 }} />
        <Checkbox checked={archived} onChange={(e) => setArchived(e.target.checked)}>Архив</Checkbox>
        {can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>Добавить</Button>}
      </>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []} size="middle"
        onRow={(r) => ({ onClick: () => nav(`/counterparties/${r.id}`), className: "clickable" })}
        columns={[
          { title: "Наименование", dataIndex: "name", sorter: (a, b) => a.name.localeCompare(b.name) },
          { title: "ИНН", dataIndex: "inn", width: 140, render: (v, r) => r.pinfl ? <>{v}<br /><small>ПИНФЛ {r.pinfl}</small></> : v },
          { title: "НДС", dataIndex: "vat_payer", width: 90, render: (v) => (v === true ? "да" : v === false ? "нет" : "?") },
          { title: "Резидент", dataIndex: "is_resident", width: 100, render: (v, r) => (v ? "да" : <Tag color="purple">нерезидент · {r.country}</Tag>) },
          { title: "Статус", dataIndex: "status", width: 200, render: (s) => <Tag color={CP_STATUSES[s]?.[1]}>{CP_STATUSES[s]?.[0] || s}</Tag> },
        ]} />
      <CounterpartyForm open={open} onClose={() => setOpen(false)} onSaved={(cp) => { setOpen(false); reload(); nav(`/counterparties/${cp.id}`); }} />
    </>
  );
}

export function CounterpartyCard() {
  const { id } = useParams();
  const nav = useNavigate();
  const { can, meta } = useAuth();
  const [edit, setEdit] = useState(false);
  const { data, reload } = useLoad<any>(`/counterparties/${id}`);
  if (!data) return null;
  const c = data.counterparty;
  const bal = data.balance || {};
  const invCols = [
    { title: "ЭСФ", render: (_: any, r: any) => <Link to={`/invoices/${r.id}`}>№ {r.number} от {fmtDate(r.date)}</Link> },
    { title: "Направление", dataIndex: "direction", render: (d: string) => (d === "in" ? "входящая" : "исходящая") },
    { title: "Сумма", dataIndex: "total_amount", align: "right" as const, render: (v: number, r: any) => fmtMoney(v, r.currency) },
    { title: "Проверка", dataIndex: "verification_status", render: (s: string) => <StatusTag status={s} /> },
    { title: "Решение", dataIndex: "decision_status", render: (s: string) => (s && meta.decisions?.[s]) || s || "—" },
  ];
  return (
    <>
      <PageTitle title={<>{c.name} <Tag color={CP_STATUSES[c.status]?.[1]}>{CP_STATUSES[c.status]?.[0]}</Tag>{c.archived_at && <Tag>архив</Tag>}</>}
        extra={<>
          <ReconciliationAct cid={c.id} />
          {can("write") && <Button icon={<EditOutlined />} onClick={() => setEdit(true)}>Изменить</Button>}
          {can("archive") && <ArchiveButton url={`/counterparties/${id}/archive`} archived={!!c.archived_at} onDone={reload} />}
        </>} />
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={14}>
          <Card size="small" title="Реквизиты">
            <KV items={[["ИНН", c.pinfl ? `${c.inn} (ПИНФЛ ${c.pinfl})` : c.inn], ["Плательщик НДС", c.vat_payer === null ? "не известно" : c.vat_payer ? "да" : "нет"],
              ["Рег. код НДС", c.vat_reg_code], ["Резидент", c.is_resident ? "да" : `нет (${c.country || "?"})`],
              ["Р/с", c.bank_account], ["МФО / банк", [c.bank_mfo, c.bank_name].filter(Boolean).join(" · ")],
              ["Адрес", c.address], ["Контакты", [c.contact_person, c.phone, c.email].filter(Boolean).join(", ")]]} />
          </Card>
        </Col>
        <Col span={10}>
          <Card size="small" title="Расчёты (по данным системы)">
            <Row gutter={8}>
              <Col span={12}><Statistic title="Долг перед поставщиком" value={fmtMoney(bal.supplier?.debt)} valueStyle={{ fontSize: 18 }} /></Col>
              <Col span={12}><Statistic title="Переплата / аванс выданный" value={fmtMoney(bal.supplier?.overpayment)} valueStyle={{ fontSize: 18 }} /></Col>
              <Col span={12}><Statistic title="Долг покупателя" value={fmtMoney(bal.customer?.debt)} valueStyle={{ fontSize: 18 }} /></Col>
              <Col span={12}><Statistic title="Неразнесённые платежи" value={fmtMoney((bal.supplier?.unallocated_payments || 0) + (bal.customer?.unallocated_payments || 0))} valueStyle={{ fontSize: 18 }} /></Col>
            </Row>
          </Card>
        </Col>
      </Row>
      <Card>
        <Tabs items={[
          { key: "c", label: `Договоры (${data.contracts.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.contracts} pagination={false}
              onRow={(r) => ({ onClick: () => nav(`/contracts/${r.id}`), className: "clickable" })}
              columns={[{ title: "Договор", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` }, { title: "Предмет", dataIndex: "subject", ellipsis: true },
                { title: "Сумма", dataIndex: "amount", align: "right", render: (v, r) => fmtMoney(v, r.currency) },
                { title: "Действует до", dataIndex: "valid_to", render: fmtDate }, { title: "Статус", dataIndex: "status", render: (s) => CONTRACT_STATUSES[s] || s }]} />) },
          { key: "s", label: `Доп. соглашения (${data.supplements.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.supplements} pagination={false}
              columns={[{ title: "ДС", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` }, { title: "Вступает в силу", dataIndex: "effective_from", render: fmtDate },
                { title: "Новая сумма", dataIndex: "new_amount", render: (v) => (v ? fmtMoney(v) : "—") }, { title: "Новый срок", dataIndex: "new_valid_to", render: fmtDate }]} />) },
          { key: "sp", label: `Спецификации (${data.specifications.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.specifications} pagination={false}
              columns={[{ title: "Спецификация", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` }, { title: "Сумма", dataIndex: "total_amount", render: (v, r) => fmtMoney(v, r.currency) }]} />) },
          { key: "p", label: `Первичные документы (${data.primary_documents.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.primary_documents} pagination={false}
              columns={[{ title: "Документ", render: (_, r) => `${r.doc_type} № ${r.number} от ${fmtDate(r.date)}` },
                { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) }, { title: "Подписан", dataIndex: "signed", render: (v) => (v ? "да" : "нет") }]} />) },
          { key: "i", label: `ЭСФ (${data.invoices.length})`, children: <Table<any> size="small" rowKey="id" dataSource={data.invoices} columns={invCols} /> },
          { key: "pay", label: `Платежи (${data.payments.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.payments}
              columns={[{ title: "Платёж", render: (_, r) => `№ ${r.number || "б/н"} от ${fmtDate(r.date)}` },
                { title: "Направление", dataIndex: "direction", render: (d) => (d === "outgoing" ? "списание" : "поступление") },
                { title: "Сумма", dataIndex: "amount", align: "right", render: (v) => fmtMoney(v) }, { title: "Назначение", dataIndex: "purpose", ellipsis: true }]} />) },
          { key: "e", label: <span>Ошибки и замечания ({data.errors.length})</span>, children: (
            <Table<any> size="small" rowKey={(r) => `${r.run_id}-${r.title}`} dataSource={data.errors}
              columns={[{ title: "Уровень", dataIndex: "severity", render: (s) => <SeverityTag s={s} /> }, { title: "Замечание", dataIndex: "title" },
                { title: "ЭСФ", dataIndex: "invoice_id", render: (v) => <Link to={`/invoices/${v}`}>открыть</Link> },
                { title: "Статус", dataIndex: "resolution_status", render: (s) => RESOLUTIONS[s] || s }, { title: "Проверка", dataIndex: "run_at", render: fmtDateTime }]} />) },
          { key: "v", label: "Результаты проверок", children: (
            <Table<any> size="small" rowKey="id" dataSource={data.verifications}
              columns={[{ title: "Дата", dataIndex: "run_at", render: fmtDateTime }, { title: "Статус", dataIndex: "status", render: (s) => <StatusTag status={s} /> },
                { title: "ЭСФ", dataIndex: "invoice_id", render: (v) => <Link to={`/invoices/${v}`}>открыть</Link> }]} />) },
          { key: "h", label: "История", children: <AuditTimeline items={data.history} /> },
        ]} />
      </Card>
      <CounterpartyForm open={edit} initial={c} onClose={() => setEdit(false)} onSaved={() => { setEdit(false); reload(); }} />
    </>
  );
}

export function AuditTimeline({ items }: { items: any[] }) {
  if (!items?.length) return <Typography.Text type="secondary">Записей нет</Typography.Text>;
  return (
    <Timeline items={items.map((h) => ({
      children: (
        <Space direction="vertical" size={0}>
          <span><b>{fmtDateTime(h.ts)}</b> · {h.user || "система"} · {h.action} · {h.entity_label}</span>
          {h.changes && Object.entries(h.changes).map(([k, v]: any) => (
            <Typography.Text key={k} type="secondary" style={{ fontSize: 12 }}>
              {k}: {Array.isArray(v) ? <>{String(v[0] ?? "—")} → {String(v[1] ?? "—")}</> : JSON.stringify(v)}
            </Typography.Text>
          ))}
          {h.details && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{h.details}</Typography.Text>}
        </Space>
      ),
    }))} />
  );
}
