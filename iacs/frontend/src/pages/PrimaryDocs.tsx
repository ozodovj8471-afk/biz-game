import { useState } from "react";
import { Alert, Button, Checkbox, Col, DatePicker, Divider, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, message } from "antd";
import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link } from "react-router-dom";
import { api, openFile, showErr } from "../api";
import { ArchiveButton, DropUpload, PageTitle, formData, useLoad } from "../components/common";
import BatchUpload from "../components/BatchUpload";
import ContractSelect from "../components/ContractSelect";
import { fmtDate, fmtMoney, toIso } from "../utils";
import { useAuth } from "../auth";

const DATES = ["date", "period_from", "period_to"];

export default function PrimaryDocs() {
  const { can, meta } = useAuth();
  const [q, setQ] = useState("");
  const { data, loading, reload } = useLoad<any[]>("/primary-documents", { q: q || undefined });
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<any>(null);
  const [form] = Form.useForm();

  const onFile = async (file: File) => {
    try {
      const r = (await api.post("/files/analyze", formData(file))).data;
      setInfo(r);
      const f = r.fields || {};
      const v: any = { file_id: r.file.id };
      if (["act_services", "act_works", "waybill", "acceptance_act"].includes(r.doc_type)) v.doc_type = r.doc_type;
      ["number", "amount_without_vat", "vat_amount", "total_amount"].forEach((k) => f[k] != null && (v[k] = f[k]));
      DATES.forEach((k) => f[k] && (v[k] = dayjs(f[k])));
      if (r.counterparty) v.counterparty_id = r.counterparty.id; else if (r.counterparty_inn) v.counterparty_inn = r.counterparty_inn;
      if (r.contract_candidates?.length === 1) v.contract_id = r.contract_candidates[0].id;
      if (f.items?.length) v.items = f.items;
      form.setFieldsValue(v);
    } catch (e) { showErr(e); }
  };

  return (
    <>
      <PageTitle title="Акты и первичные документы" extra={<>
        <Input.Search placeholder="Номер, контрагент" allowClear onSearch={setQ} style={{ width: 260 }} />
        {can("write") && <BatchUpload onDone={reload} />}
        {can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setInfo(null); setOpen(true); }}>Загрузить документ</Button>}
      </>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []}
        columns={[
          { title: "Документ", render: (_, r) => <><b>{meta.primary_doc_types?.[r.doc_type] || r.doc_type}</b> № {r.number} от {fmtDate(r.date)}</> },
          { title: "Контрагент", dataIndex: "counterparty_name" },
          { title: "Период", render: (_, r) => (r.period_from ? `${fmtDate(r.period_from)} – ${fmtDate(r.period_to)}` : "—") },
          { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v, r) => fmtMoney(v, r.currency) },
          { title: "Подписан", dataIndex: "signed", render: (v) => (v ? "да" : <Tag color="orange">нет</Tag>) },
          { title: "ЭСФ", dataIndex: "invoice_ids", render: (ids: number[]) => ids?.length ? ids.map((i) => <Link key={i} to={`/invoices/${i}`}>#{i} </Link>) : <Tag>не связан</Tag> },
          { title: "", render: (_, r) => <Space>{r.file_id && <a onClick={() => openFile(r.file_id)}>файл</a>}{can("archive") && <ArchiveButton url={`/primary-documents/${r.id}/archive`} onDone={reload} />}</Space> },
        ]} />
      <Modal title="Первичный документ" open={open} width={1000} destroyOnHidden onCancel={() => setOpen(false)} onOk={() => form.submit()} okText="Сохранить">
        <DropUpload accept=".pdf,.docx,.txt,.jpg,.jpeg,.png,.tif" onFile={onFile} hint="Акт, накладная, акт приёма-передачи: реквизиты и суммы будут распознаны — проверьте перед сохранением" />
        {info && <Alert style={{ marginTop: 12 }} type={info.warning || info.type_warning ? "warning" : "info"} showIcon
          message={`Распознано: ${info.doc_type_title || info.doc_type}`}
          description={(info.type_warning || info.warning) && <>{info.type_warning && <div>{info.type_warning}</div>}{info.warning}</>} />}
        <Divider />
        <Form form={form} layout="vertical" initialValues={{ doc_type: "act_services", direction: "in", signed: true, currency: "UZS" }} onFinish={async (v) => {
          const body: any = { ...v };
          DATES.forEach((k) => (body[k] = toIso(body[k])));
          try { await api.post("/primary-documents", body); message.success("Сохранено"); setOpen(false); reload(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="file_id" hidden><Input /></Form.Item>
          <Row gutter={12}>
            <Col span={6}><Form.Item name="doc_type" label="Тип"><Select options={Object.entries(meta.primary_doc_types || {}).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
            <Col span={4}><Form.Item name="number" label="Номер" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={4}><Form.Item name="date" label="Дата"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={5}><Form.Item name="period_from" label="Период с"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={5}><Form.Item name="period_to" label="по"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={6}><Form.Item name="counterparty_inn" label="ИНН контрагента" tooltip="или выберите договор — контрагент возьмётся из него"><Input /></Form.Item></Col>
            <Col span={10}><Form.Item name="contract_id" label="Договор"><ContractSelect /></Form.Item></Col>
            <Col span={4}><Form.Item name="direction" label="Направление"><Select options={[{ value: "in", label: "входящий" }, { value: "out", label: "исходящий" }]} /></Form.Item></Col>
            <Col span={4}><Form.Item name="signed" valuePropName="checked" label=" "><Checkbox>Подписан</Checkbox></Form.Item></Col>
            <Col span={6}><Form.Item name="amount_without_vat" label="Без НДС"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={6}><Form.Item name="vat_amount" label="НДС"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={6}><Form.Item name="total_amount" label="Итого"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={6}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB"].map((v) => ({ value: v }))} /></Form.Item></Col>
          </Row>
          <Form.List name="items">
            {(fields, { add, remove }) => (
              <>
                {fields.map(({ key, name }) => (
                  <Space key={key} align="baseline" style={{ display: "flex" }}>
                    <Form.Item name={[name, "name"]} rules={[{ required: true, message: "наименование" }]}><Input placeholder="Наименование" style={{ width: 340 }} /></Form.Item>
                    <Form.Item name={[name, "unit"]}><Input placeholder="Ед." style={{ width: 70 }} /></Form.Item>
                    <Form.Item name={[name, "quantity"]}><InputNumber placeholder="Кол-во" /></Form.Item>
                    <Form.Item name={[name, "price"]}><InputNumber placeholder="Цена" style={{ width: 140 }} /></Form.Item>
                    <Form.Item name={[name, "amount"]}><InputNumber placeholder="Сумма" style={{ width: 140 }} /></Form.Item>
                    <Form.Item name={[name, "total"]}><InputNumber placeholder="С НДС" style={{ width: 140 }} /></Form.Item>
                    <MinusCircleOutlined onClick={() => remove(name)} />
                  </Space>
                ))}
                <Button type="dashed" onClick={() => add()} icon={<PlusOutlined />}>Строки документа (необязательно)</Button>
              </>
            )}
          </Form.List>
        </Form>
      </Modal>
    </>
  );
}
