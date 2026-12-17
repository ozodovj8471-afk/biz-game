import { useState } from "react";
import { Alert, Button, Col, DatePicker, Divider, Form, Input, InputNumber, Modal, Row, Select, Table, Tag, message } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link } from "react-router-dom";
import { api, openFile, showErr } from "../api";
import { ArchiveButton, DropUpload, PageTitle, formData, useLoad } from "../components/common";
import ContractSelect from "../components/ContractSelect";
import { fmtDate, fmtMoney, toIso } from "../utils";
import { useAuth } from "../auth";

const DATES = ["date", "effective_from", "new_valid_to"];

export default function Supplements() {
  const { can } = useAuth();
  const { data, loading, reload } = useLoad<any[]>("/supplements");
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();
  const [info, setInfo] = useState<any>(null);

  const onFile = async (file: File) => {
    try {
      const r = (await api.post("/files/analyze", formData(file, { kind: "supplement" }))).data;
      setInfo(r);
      const f = r.fields || {};
      const vals: any = { file_id: r.file.id, extracted: f };
      ["number", "new_amount", "new_monthly_amount", "new_subject", "new_payment_terms", "new_payment_days", "new_requisites"].forEach((k) => f[k] != null && (vals[k] = f[k]));
      DATES.forEach((k) => f[k] && (vals[k] = dayjs(f[k])));
      if (r.contract_candidates?.length === 1) vals.contract_id = r.contract_candidates[0].id;
      if (f.changes?.length) vals.other_changes = f.changes;
      form.setFieldsValue(vals);
    } catch (e) { showErr(e); }
  };

  return (
    <>
      <PageTitle title="Дополнительные соглашения" extra={can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setInfo(null); setOpen(true); }}>Загрузить ДС</Button>} />
      <Alert style={{ marginBottom: 12 }} type="info" showIcon
        message="Доп. соглашение автоматически изменяет действующие условия договора с даты вступления в силу. Проверка ЭСФ использует условия с учётом ДС, первоначальные условия сохраняются в истории." />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []}
        columns={[
          { title: "ДС", render: (_, r) => <b>№ {r.number} от {fmtDate(r.date)}</b> },
          { title: "Договор", render: (_, r) => <Link to={`/contracts/${r.contract_id}`}>{r.contract_label}</Link> },
          { title: "Контрагент", dataIndex: "counterparty_name" },
          { title: "В силе с", render: (_, r) => fmtDate(r.effective_from || r.date) },
          { title: "Изменения", render: (_, r) => [r.new_amount && `сумма → ${fmtMoney(r.new_amount)}`, r.new_valid_to && `срок → ${fmtDate(r.new_valid_to)}`, r.new_subject && "предмет",
            r.new_payment_terms && "порядок оплаты", r.new_payment_days && `срок оплаты → ${r.new_payment_days} дн.`, r.new_monthly_amount && `плата в месяц → ${fmtMoney(r.new_monthly_amount)}`, r.new_currency && `валюта → ${r.new_currency}`, r.other_changes?.length && `прочие (${r.other_changes.length})`].filter(Boolean).join("; ") },
          { title: "Статус", dataIndex: "status", render: (s) => <Tag color={s === "active" ? "green" : "default"}>{s === "active" ? "действует" : s}</Tag> },
          { title: "", render: (_, r) => <>{r.file_id && <a onClick={() => openFile(r.file_id)}>файл</a>} {can("archive") && <ArchiveButton url={`/supplements/${r.id}/archive`} onDone={reload} />}</> },
        ]} />
      <Modal title="Дополнительное соглашение" open={open} width={860} destroyOnHidden onCancel={() => setOpen(false)} onOk={() => form.submit()} okText="Сохранить">
        <DropUpload accept=".pdf,.docx,.txt,.jpg,.png" onFile={onFile} hint="Номер, дата, ссылка на договор и изменения будут распознаны автоматически" />
        {info && (
          <Alert style={{ marginTop: 12 }} type={info.contract_candidates?.length === 1 ? "success" : "warning"} showIcon
            message={info.contract_candidates?.length === 1 ? "Договор найден автоматически" :
              info.fields?.contract_number ? `Договор № ${info.fields.contract_number} ${info.contract_candidates?.length ? "— найдено несколько, выберите вручную" : "не найден в базе — выберите вручную"}` : "Номер договора не распознан — выберите договор вручную"} />
        )}
        <Divider />
        <Form form={form} layout="vertical" initialValues={{ status: "active" }} onFinish={async (v) => {
          const body: any = { ...v };
          DATES.forEach((k) => (body[k] = toIso(body[k])));
          try {
            await api.post("/supplements", body);
            message.success("ДС сохранено, условия договора обновлены"); setOpen(false); reload();
          } catch (e) { showErr(e); }
        }}>
          <Form.Item name="file_id" hidden><Input /></Form.Item>
          <Form.Item name="extracted" hidden><Input /></Form.Item>
          <Form.Item name="other_changes" hidden><Input /></Form.Item>
          <Row gutter={12}>
            <Col span={12}><Form.Item name="contract_id" label="Договор" rules={[{ required: true }]}><ContractSelect /></Form.Item></Col>
            <Col span={4}><Form.Item name="number" label="Номер ДС" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={4}><Form.Item name="date" label="Дата"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="effective_from" label="Вступает в силу"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="new_amount" label="Новая сумма договора"><InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
            <Col span={8}><Form.Item name="new_valid_to" label="Новый срок действия"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
            <Col span={8}><Form.Item name="new_payment_days" label="Новый срок оплаты, дн."><InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
            <Col span={8}><Form.Item name="new_monthly_amount" label="Новая плата в месяц"><InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
            <Col span={8}><Form.Item name="new_currency" label="Новая валюта"><Select allowClear options={["UZS", "USD", "EUR", "RUB"].map((v) => ({ value: v }))} /></Form.Item></Col>
            <Col span={16}><Form.Item name="new_subject" label="Новый предмет"><Input /></Form.Item></Col>
            <Col span={24}><Form.Item name="new_payment_terms" label="Новый порядок оплаты"><Input.TextArea rows={2} /></Form.Item></Col>
            <Col span={24}><Form.Item name="new_requisites" label="Новые реквизиты"><Input.TextArea rows={2} /></Form.Item></Col>
          </Row>
        </Form>
      </Modal>
    </>
  );
}
