import { useEffect } from "react";
import { Alert, Checkbox, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Button } from "antd";
import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { api, showErr } from "../api";
import { toIso } from "../utils";
import { useAuth } from "../auth";

/** Ввод ЭСФ вручную или подтверждение данных, распознанных из PDF/скана. Ничего не сохраняется без нажатия «Сохранить». */
export default function InvoiceForm({ open, proposal, onClose, onSaved }: { open: boolean; proposal?: any; onClose: () => void; onSaved: (id: number) => void }) {
  const { meta, org } = useAuth();
  const [form] = Form.useForm();
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    const f = proposal?.fields || {};
    form.setFieldsValue({
      ...f, file_id: proposal?.file_id, buyer_inn: f.buyer_inn || org?.inn,
      date: f.date ? dayjs(f.date) : null, contract_date: f.contract_date ? dayjs(f.contract_date) : null,
      items: f.items?.length ? f.items : [{ name: "", quantity: 1 }],
    });
  }, [open, proposal, form, org]);
  return (
    <Modal title={proposal ? "Проверьте распознанные данные ЭСФ" : "ЭСФ — ручной ввод"} open={open} width={1100} destroyOnHidden
      onCancel={onClose} onOk={() => form.submit()} okText="Сохранить">
      {proposal && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={proposal.warning}
        description={proposal.extraction_error ? `Ошибка извлечения текста: ${proposal.extraction_error}` : `Метод извлечения: ${proposal.extraction_method}`} />}
      <Form form={form} layout="vertical" initialValues={{ direction: "in", esf_status: "unknown", kind: "standard", currency: "UZS" }}
        onFinish={async (v) => {
          try {
            const r = await api.post("/invoices", { ...v, date: toIso(v.date), contract_date: toIso(v.contract_date) });
            onSaved(r.data.id);
          } catch (e) { showErr(e); }
        }}>
        <Form.Item name="file_id" hidden><Input /></Form.Item>
        <Row gutter={12}>
          <Col span={4}><Form.Item name="number" label="Номер ЭСФ" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={4}><Form.Item name="date" label="Дата" rules={[{ required: true }]}><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={4}><Form.Item name="seller_inn" label="ИНН продавца" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={6}><Form.Item name="seller_name" label="Продавец"><Input /></Form.Item></Col>
          <Col span={6}><Form.Item name="buyer_inn" label="ИНН покупателя"><Input /></Form.Item></Col>
          <Col span={4}><Form.Item name="contract_number" label="№ договора (из ЭСФ)"><Input /></Form.Item></Col>
          <Col span={4}><Form.Item name="contract_date" label="Дата договора"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={4}><Form.Item name="esf_status" label="Статус в системе ЭСФ"><Select options={Object.entries(meta.esf_statuses || {}).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
          <Col span={4}><Form.Item name="kind" label="Вид"><Select options={[{ value: "standard", label: "Стандартная" }, { value: "corrective", label: "Исправленная" }, { value: "additional", label: "Дополнительная" }]} /></Form.Item></Col>
          <Col span={3}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB"].map((v) => ({ value: v }))} /></Form.Item></Col>
          <Col span={5}><Form.Item name="is_foreign" valuePropName="checked" label=" "><Checkbox>Инвойс нерезидента</Checkbox></Form.Item></Col>
        </Row>
        <Form.List name="items">
          {(fields, { add, remove }) => (
            <>
              {fields.map(({ key, name }) => (
                <Space key={key} align="baseline" wrap style={{ display: "flex" }}>
                  <Form.Item name={[name, "name"]} rules={[{ required: true, message: "наименование" }]}><Input placeholder="Наименование товара/услуги" style={{ width: 300 }} /></Form.Item>
                  <Form.Item name={[name, "catalog_code"]}><Input placeholder="ИКПУ" style={{ width: 150 }} /></Form.Item>
                  <Form.Item name={[name, "unit"]}><Input placeholder="Ед." style={{ width: 60 }} /></Form.Item>
                  <Form.Item name={[name, "quantity"]}><InputNumber placeholder="Кол-во" min={0} style={{ width: 90 }} /></Form.Item>
                  <Form.Item name={[name, "price"]}><InputNumber placeholder="Цена" min={0} style={{ width: 130 }} /></Form.Item>
                  <Form.Item name={[name, "amount"]}><InputNumber placeholder="Стоимость" style={{ width: 140 }} /></Form.Item>
                  <Form.Item name={[name, "vat_rate"]}><InputNumber placeholder="НДС %" min={0} max={100} style={{ width: 80 }} /></Form.Item>
                  <Form.Item name={[name, "vat_amount"]}><InputNumber placeholder="НДС" style={{ width: 120 }} /></Form.Item>
                  <Form.Item name={[name, "total"]}><InputNumber placeholder="С НДС" style={{ width: 140 }} /></Form.Item>
                  <MinusCircleOutlined onClick={() => remove(name)} />
                </Space>
              ))}
              <Button type="dashed" onClick={() => add({ quantity: 1 })} icon={<PlusOutlined />}>Добавить строку</Button>
            </>
          )}
        </Form.List>
        <Row gutter={12} style={{ marginTop: 12 }}>
          <Col span={6}><Form.Item name="amount_without_vat" label="Итого без НДС" tooltip="Пусто — сумма по строкам"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="vat_amount" label="НДС"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="total_amount" label="Итого с НДС"><InputNumber style={{ width: "100%" }} /></Form.Item></Col>
        </Row>
      </Form>
    </Modal>
  );
}
