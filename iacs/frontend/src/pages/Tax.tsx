import { useState } from "react";
import { Alert, Button, Card, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Statistic, Table, Tabs, Typography, Upload, message } from "antd";
import { EditOutlined, UploadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link } from "react-router-dom";
import { api, showErr } from "../api";
import { LegalRefs, PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtDateTime, fmtMoney, NormStatus, SeverityTag, toIso } from "../utils";
import { useAuth } from "../auth";

const REGIMES: Record<string, string> = { general: "Общий режим (НДС + налог на прибыль)", simplified_vat: "Упрощённый НДС", turnover: "Налог с оборота" };

export default function Tax() {
  const { me } = useAuth();
  const { data } = useLoad<any>("/tax/overview");
  const norms = useLoad<any>("/norms");
  const [edit, setEdit] = useState<any>(null);
  const [rate, setRate] = useState<any>(null);
  const [form] = Form.useForm();
  const [rform] = Form.useForm();
  const admin = me?.is_superadmin;
  const d = data || {};
  return (
    <>
      <PageTitle title="Налоговый контроль" />
      <Tabs items={[
        { key: "o", label: "Результаты", children: (
          <>
            <Row gutter={16} style={{ marginBottom: 16 }}>
              <Col span={8}><Card><Statistic title="НДС, который может быть принят к зачёту" value={fmtMoney(d.vat_credit_allowed)} valueStyle={{ color: "#389e0d" }} /></Card></Col>
              <Col span={8}><Card><Statistic title="НДС без подтверждения права на зачёт" value={fmtMoney(d.vat_not_confirmed)} valueStyle={{ color: "#cf1322" }} /></Card></Col>
              <Col span={8}><Card><Statistic title="Режим налогообложения" value={REGIMES[d.regime] || d.regime || "—"} valueStyle={{ fontSize: 16 }} />
                <Typography.Text type="secondary">{d.vat_payer ? "плательщик НДС" : "не плательщик НДС"}</Typography.Text></Card></Col>
            </Row>
            <Table<any> rowKey="id" dataSource={d.findings || []} size="small"
              columns={[
                { title: "Уровень", dataIndex: "severity", width: 130, render: (s) => <SeverityTag s={s} /> },
                { title: "ЭСФ", render: (_, f) => <Link to={`/invoices/${f.invoice_id}`}>№ {f.invoice_number} от {fmtDate(f.invoice_date)}</Link> },
                { title: "Поставщик", dataIndex: "seller_name" },
                { title: "Налоговый риск", render: (_, f) => <><b>{f.title}</b><div>{f.description}</div>{f.action && <div><b>Действие:</b> {f.action}</div>}<LegalRefs refs={f.legal_refs} /></> },
              ]} />
          </>) },
        { key: "n", label: "Законодательная база", children: (
          <>
            <Alert type="warning" showIcon style={{ marginBottom: 12 }}
              message="Нормы и ставки хранятся как данные и обновляются без изменения программы."
              description="Статус «проверена» присваивается только после сверки с официальным текстом (lex.uz). Нормы без такой сверки помечаются в заключениях как требующие дополнительной проверки." />
            {admin && (
              <Upload accept=".json" showUploadList={false} customRequest={async ({ file }) => {
                const fd = new FormData(); fd.append("file", file as File);
                try { const r = (await api.post("/norms/import", fd)).data; message.success(`Обновлено норм: ${r.norms}, ставок: ${r.rates}`); norms.reload(); } catch (e) { showErr(e); }
              }}><Button icon={<UploadOutlined />} style={{ marginBottom: 12 }}>Загрузить обновление базы (JSON)</Button></Upload>
            )}
            <Table<any> rowKey="id" size="small" dataSource={norms.data?.norms || []} pagination={{ pageSize: 50 }}
              columns={[
                { title: "Код", dataIndex: "code", width: 170 },
                { title: "Норма", render: (_, n) => <><b>{n.act_name}{n.article ? `, ст. ${n.article}` : ""}</b> — {n.title}<div style={{ fontSize: 12 }}>{n.summary}</div>
                  {n.source_url && <a href={n.source_url} target="_blank" rel="noreferrer">{n.source_url}</a>}</> },
                { title: "Статус", width: 200, render: (_, n) => <><NormStatus s={n.verification_status} />{n.verified_at && <div style={{ fontSize: 12 }}>{n.verified_by_name}, {fmtDateTime(n.verified_at)}</div>}
                  {n.verification_note && <div style={{ fontSize: 12, color: "#888" }}>{n.verification_note}</div>}</> },
                ...(admin ? [{ title: "", width: 60, render: (_: any, n: any) => <Button size="small" icon={<EditOutlined />} onClick={() => { setEdit(n); form.setFieldsValue({ ...n, effective_from: n.effective_from ? dayjs(n.effective_from) : null }); }} /> }] : []),
              ]} />
            <Typography.Title level={5} style={{ marginTop: 16 }}>Ставки</Typography.Title>
            <Table<any> rowKey="id" size="small" pagination={false} dataSource={norms.data?.rates || []}
              columns={[{ title: "Ключ", dataIndex: "key" }, { title: "Ставка", dataIndex: "title" }, { title: "Значение, %", dataIndex: "value" },
                { title: "Действует", render: (_, r) => `с ${fmtDate(r.effective_from)}${r.effective_to ? ` по ${fmtDate(r.effective_to)}` : ""}` },
                { title: "Статус", dataIndex: "verification_status", render: (s) => <NormStatus s={s} /> }, { title: "Примечание", dataIndex: "note" },
                ...(admin ? [{ title: "", render: (_: any, r: any) => <Button size="small" icon={<EditOutlined />} onClick={() => { setRate(r); rform.setFieldsValue({ ...r, effective_from: dayjs(r.effective_from), effective_to: r.effective_to ? dayjs(r.effective_to) : null }); }} /> }] : [])]} />
            {admin && <Button style={{ marginTop: 8 }} onClick={() => { setRate({}); rform.resetFields(); }}>Добавить ставку</Button>}
          </>) },
      ]} />
      <Modal title="Норма законодательства" open={!!edit} width={760} onCancel={() => setEdit(null)} onOk={() => form.submit()} destroyOnHidden>
        <Form form={form} layout="vertical" onFinish={async (v) => {
          try { await api.post("/norms", { ...v, effective_from: toIso(v.effective_from) }); message.success("Сохранено"); setEdit(null); norms.reload(); } catch (e) { showErr(e); }
        }}>
          <Row gutter={12}>
            <Col span={8}><Form.Item name="code" label="Код"><Input disabled={!!edit?.id} /></Form.Item></Col>
            <Col span={16}><Form.Item name="act_name" label="Нормативный акт" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={6}><Form.Item name="article" label="Статья"><Input /></Form.Item></Col>
            <Col span={6}><Form.Item name="part" label="Часть/пункт"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="title" label="Название" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={24}><Form.Item name="summary" label="Краткое содержание"><Input.TextArea rows={3} /></Form.Item></Col>
            <Col span={16}><Form.Item name="source_url" label="Ссылка на официальный текст"><Input /></Form.Item></Col>
            <Col span={8}><Form.Item name="effective_from" label="Действует с"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={12}><Form.Item name="verification_status" label="Статус проверки"><Select options={Object.entries(norms.data?.statuses || {}).map(([value, label]) => ({ value, label: String(label) }))} /></Form.Item></Col>
            <Col span={12}><Form.Item name="verification_note" label="Комментарий проверки"><Input /></Form.Item></Col>
          </Row>
        </Form>
      </Modal>
      <Modal title="Налоговая ставка" open={!!rate} onCancel={() => setRate(null)} onOk={() => rform.submit()} destroyOnHidden>
        <Form form={rform} layout="vertical" initialValues={{ verification_status: "needs_verification" }} onFinish={async (v) => {
          try { await api.post("/tax-rates", { ...v, effective_from: toIso(v.effective_from), effective_to: toIso(v.effective_to) }); message.success("Сохранено"); setRate(null); norms.reload(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="key" label="Ключ (vat_standard, vat_simplified, profit_tax, nonres_wht_services…)" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="title" label="Название" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="value" label="Значение, %" rules={[{ required: true }]}><InputNumber min={0} max={100} /></Form.Item>
          <Form.Item name="effective_from" label="Действует с" rules={[{ required: true }]}><DatePicker format="DD.MM.YYYY" /></Form.Item>
          <Form.Item name="effective_to" label="Действует по"><DatePicker format="DD.MM.YYYY" /></Form.Item>
          <Form.Item name="verification_status" label="Статус"><Select options={Object.entries(norms.data?.statuses || {}).map(([value, label]) => ({ value, label: String(label) }))} /></Form.Item>
          <Form.Item name="note" label="Примечание / источник"><Input /></Form.Item>
        </Form>
      </Modal>
    </>
  );
}
