import { useEffect, useState } from "react";
import { Alert, Button, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, message } from "antd";
import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link } from "react-router-dom";
import { api, showErr } from "../api";
import { ArchiveButton, DropUpload, PageTitle, formData, useLoad } from "../components/common";
import ContractSelect from "../components/ContractSelect";
import { fmtDate, fmtMoney, toIso } from "../utils";
import { useAuth } from "../auth";

export const VAT_FLAG = [{ value: "yes", label: "с НДС" }, { value: "no", label: "без НДС" }, { value: "unknown", label: "не указано" }];
const toFlag = (v: boolean | null | undefined) => (v === true ? "yes" : v === false ? "no" : "unknown");
const fromFlag = (v: string) => (v === "yes" ? true : v === "no" ? false : null);

export function vatTag(v: boolean | null | undefined) {
  return v === true ? <Tag>цены с НДС</Tag> : v === false ? <Tag>цены без НДС</Tag> : null;
}

/** Форма спецификации. initial — предложение (например, цены из таблицы договора): бухгалтер проверяет и сохраняет. */
export function SpecForm({ open, initial, note, onClose, onSaved }: { open: boolean; initial?: any; note?: string; onClose: () => void; onSaved: () => void }) {
  const [form] = Form.useForm();
  const [info, setInfo] = useState<string | null>(null);
  useEffect(() => {
    if (open) {
      form.resetFields();
      const i = initial || {};
      form.setFieldsValue({ currency: "UZS", items: [{}], ...i, date: i.date ? dayjs(i.date) : undefined, vat: toFlag(i.prices_include_vat) });
      setInfo(null);
    }
  }, [open]);

  const onFile = async (file: File) => {
    try {
      const r = (await api.post("/files/analyze", formData(file, { kind: "specification" }))).data;
      const p = r.prices;
      const f = r.fields || {};
      const v: any = { file_id: r.file.id };
      if (f.number) v.number = f.number;
      if (f.date) v.date = dayjs(f.date);
      if (r.contract_candidates?.length === 1) v.contract_id = r.contract_candidates[0].id;
      if (p?.items?.length) { v.items = p.items; v.vat = toFlag(p.prices_include_vat); }
      form.setFieldsValue(v);
      setInfo(p?.items?.length ? `Найдено позиций: ${p.items.length} (${p.sources}). Проверьте наименования, количество и цены.`
        : "Таблица цен в файле не найдена — заполните позиции вручную.");
    } catch (e) { showErr(e); }
  };

  return (
    <Modal title="Спецификация" open={open} width={1000} destroyOnHidden onCancel={onClose} onOk={() => form.submit()} okText="Сохранить">
      {note && <Alert style={{ marginBottom: 12 }} type="info" showIcon message={note} />}
      <DropUpload accept=".pdf,.docx" onFile={onFile} hint="PDF или DOCX спецификации / приложения: позиции заполнятся из таблицы цен" />
      {info && <Alert style={{ marginTop: 8 }} type="warning" showIcon message={info} />}
      <Form form={form} layout="vertical" style={{ marginTop: 12 }} onFinish={async (v) => {
        try {
          const { vat, ...rest } = v;
          const r = await api.post("/specifications", { ...rest, prices_include_vat: fromFlag(vat), date: toIso(v.date), delivery_date: toIso(v.delivery_date) });
          if (r.data.warnings?.length) message.warning(r.data.warnings.join("; "), 8); else message.success("Сохранено");
          onSaved();
        } catch (e) { showErr(e); }
      }}>
        <Form.Item name="file_id" hidden><Input /></Form.Item>
        <Row gutter={12}>
          <Col span={9}><Form.Item name="contract_id" label="Договор" rules={[{ required: true }]}><ContractSelect /></Form.Item></Col>
          <Col span={4}><Form.Item name="number" label="Номер" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={4}><Form.Item name="date" label="Дата"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={2}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB"].map((x) => ({ value: x }))} /></Form.Item></Col>
          <Col span={3}><Form.Item name="vat" label="Цены" rules={[{ required: true }]} tooltip="Цена в ЭСФ всегда без НДС; при «с НДС» сравнение идёт с ценой ЭСФ с учётом ставки НДС">
            <Select options={VAT_FLAG} /></Form.Item></Col>
          <Col span={2}><Form.Item name="delivery_date" label="Срок поставки"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
        </Row>
        <Form.List name="items">
          {(fields, { add, remove }) => (
            <>
              {fields.map(({ key, name }) => (
                <Space key={key} align="baseline" style={{ display: "flex" }}>
                  <Form.Item name={[name, "name"]} rules={[{ required: true, message: "наименование" }]}><Input placeholder="Наименование" style={{ width: 340 }} /></Form.Item>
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
  );
}

export const SPEC_ITEM_COLUMNS = [{ title: "Наименование", dataIndex: "name" }, { title: "Ед.", dataIndex: "unit" }, { title: "Кол-во", dataIndex: "quantity" },
  { title: "Цена", dataIndex: "price", render: (v: number) => fmtMoney(v) }, { title: "Сумма", dataIndex: "amount", render: (v: number) => fmtMoney(v) },
  { title: "НДС %", dataIndex: "vat_rate" }];

export default function Specifications() {
  const { can } = useAuth();
  const { data, loading, reload } = useLoad<any[]>("/specifications");
  const [open, setOpen] = useState(false);
  return (
    <>
      <PageTitle title="Спецификации" extra={can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>Добавить</Button>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []}
        expandable={{ expandedRowRender: (s) => <Table<any> size="small" rowKey="id" pagination={false} dataSource={s.items} columns={SPEC_ITEM_COLUMNS} /> }}
        columns={[
          { title: "Спецификация", render: (_, r) => <><b>№ {r.number} от {fmtDate(r.date)}</b> {vatTag(r.prices_include_vat)}</> },
          { title: "Договор", render: (_, r) => <Link to={`/contracts/${r.contract_id}`}>{r.contract_label}</Link> },
          { title: "Контрагент", dataIndex: "counterparty_name" },
          { title: "Сумма", align: "right", render: (_, r) => fmtMoney(r.total_amount, r.currency) },
          { title: "Срок поставки", dataIndex: "delivery_date", render: fmtDate },
          { title: "Предупреждения", dataIndex: "warnings", render: (w: string[]) => w?.length ? <Alert type="warning" message={w.join("; ")} /> : null },
          { title: "", render: (_, r) => can("archive") && <ArchiveButton url={`/specifications/${r.id}/archive`} onDone={reload} /> },
        ]} />
      <SpecForm open={open} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); reload(); }} />
    </>
  );
}
