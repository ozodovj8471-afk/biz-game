import { useState } from "react";
import { Alert, Button, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Table, message } from "antd";
import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { Link } from "react-router-dom";
import { api, showErr } from "../api";
import { ArchiveButton, PageTitle, useLoad } from "../components/common";
import ContractSelect from "../components/ContractSelect";
import { fmtDate, fmtMoney, toIso } from "../utils";
import { useAuth } from "../auth";

export default function Specifications() {
  const { can } = useAuth();
  const { data, loading, reload } = useLoad<any[]>("/specifications");
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();
  return (
    <>
      <PageTitle title="Спецификации" extra={can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setOpen(true); }}>Добавить</Button>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []}
        expandable={{ expandedRowRender: (s) => (
          <Table<any> size="small" rowKey="id" pagination={false} dataSource={s.items}
            columns={[{ title: "Наименование", dataIndex: "name" }, { title: "Ед.", dataIndex: "unit" }, { title: "Кол-во", dataIndex: "quantity" },
              { title: "Цена", dataIndex: "price", render: (v) => fmtMoney(v) }, { title: "Сумма", dataIndex: "amount", render: (v) => fmtMoney(v) }, { title: "НДС %", dataIndex: "vat_rate" }]} />) }}
        columns={[
          { title: "Спецификация", render: (_, r) => <b>№ {r.number} от {fmtDate(r.date)}</b> },
          { title: "Договор", render: (_, r) => <Link to={`/contracts/${r.contract_id}`}>{r.contract_label}</Link> },
          { title: "Контрагент", dataIndex: "counterparty_name" },
          { title: "Сумма", align: "right", render: (_, r) => fmtMoney(r.total_amount, r.currency) },
          { title: "Срок поставки", dataIndex: "delivery_date", render: fmtDate },
          { title: "Предупреждения", dataIndex: "warnings", render: (w: string[]) => w?.length ? <Alert type="warning" message={w.join("; ")} /> : null },
          { title: "", render: (_, r) => can("archive") && <ArchiveButton url={`/specifications/${r.id}/archive`} onDone={reload} /> },
        ]} />
      <Modal title="Спецификация" open={open} width={960} destroyOnHidden onCancel={() => setOpen(false)} onOk={() => form.submit()} okText="Сохранить">
        <Form form={form} layout="vertical" initialValues={{ currency: "UZS", items: [{}] }} onFinish={async (v) => {
          try {
            const r = await api.post("/specifications", { ...v, date: toIso(v.date), delivery_date: toIso(v.delivery_date) });
            if (r.data.warnings?.length) message.warning(r.data.warnings.join("; "), 8); else message.success("Сохранено");
            setOpen(false); reload();
          } catch (e) { showErr(e); }
        }}>
          <Row gutter={12}>
            <Col span={10}><Form.Item name="contract_id" label="Договор" rules={[{ required: true }]}><ContractSelect /></Form.Item></Col>
            <Col span={4}><Form.Item name="number" label="Номер" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={4}><Form.Item name="date" label="Дата"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={3}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB"].map((v) => ({ value: v }))} /></Form.Item></Col>
            <Col span={3}><Form.Item name="delivery_date" label="Срок поставки"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          </Row>
          <Form.List name="items">
            {(fields, { add, remove }) => (
              <>
                {fields.map(({ key, name }) => (
                  <Space key={key} align="baseline" style={{ display: "flex" }}>
                    <Form.Item name={[name, "name"]} rules={[{ required: true, message: "наименование" }]}><Input placeholder="Наименование" style={{ width: 320 }} /></Form.Item>
                    <Form.Item name={[name, "unit"]}><Input placeholder="Ед." style={{ width: 70 }} /></Form.Item>
                    <Form.Item name={[name, "quantity"]}><InputNumber placeholder="Кол-во" min={0} /></Form.Item>
                    <Form.Item name={[name, "price"]}><InputNumber placeholder="Цена" min={0} style={{ width: 140 }} /></Form.Item>
                    <Form.Item name={[name, "amount"]}><InputNumber placeholder="Сумма (авто)" min={0} style={{ width: 150 }} /></Form.Item>
                    <Form.Item name={[name, "vat_rate"]}><InputNumber placeholder="НДС %" min={0} max={100} /></Form.Item>
                    <MinusCircleOutlined onClick={() => remove(name)} />
                  </Space>
                ))}
                <Button type="dashed" onClick={() => add()} icon={<PlusOutlined />}>Добавить позицию</Button>
              </>
            )}
          </Form.List>
        </Form>
      </Modal>
    </>
  );
}
