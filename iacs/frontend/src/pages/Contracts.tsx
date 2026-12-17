import { useState } from "react";
import { Alert, Button, Card, Checkbox, Col, DatePicker, Divider, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tabs, Tag, Typography, message } from "antd";
import { EditOutlined, FileSearchOutlined, PlusOutlined, RobotOutlined, SwapOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, openFile, showErr } from "../api";
import { ArchiveButton, DropUpload, FindingsTable, KV, PageTitle, formData, useLoad } from "../components/common";
import { DIRECTIONS, fmtDate, fmtDateTime, fmtMoney, StatusTag, toIso } from "../utils";
import { useAuth } from "../auth";
import BatchUpload from "../components/BatchUpload";
import { SPEC_ITEM_COLUMNS, SpecForm, vatTag } from "./Specifications";

const DATE_FIELDS = ["date", "valid_from", "valid_to"];

function toForm(v: any) {
  const o: any = { ...v };
  DATE_FIELDS.forEach((k) => (o[k] = o[k] ? dayjs(o[k]) : null));
  return o;
}
function fromForm(v: any) {
  const o: any = { ...v };
  DATE_FIELDS.forEach((k) => (o[k] = toIso(o[k])));
  return o;
}

/** Форма договора: создание из распознанного файла (поля предзаполнены, бухгалтер проверяет) или редактирование. */
export function ContractForm({ open, initial, onClose, onSaved }: { open: boolean; initial?: any; onClose: () => void; onSaved: (id: number) => void }) {
  const { meta } = useAuth();
  const [form] = Form.useForm();
  const [analysis, setAnalysis] = useState<any>(null);
  const [cps, setCps] = useState<any[]>([]);
  const isEdit = !!initial?.id;

  const searchCp = async (q: string) => {
    try { setCps((await api.get("/counterparties", { params: { q } })).data.slice(0, 30)); } catch { /* ignore */ }
  };

  const onFile = async (file: File) => {
    try {
      const r = (await api.post("/files/analyze", formData(file, { kind: "contract" }))).data;
      setAnalysis(r);
      const f = r.fields || {};
      form.setFieldsValue(toForm({
        ...Object.fromEntries(Object.entries(f).filter(([, v]) => v !== null && v !== undefined)),
        file_id: r.file.id, extracted: f,
        counterparty_id: r.counterparty?.id, counterparty_inn: r.counterparty ? undefined : r.counterparty_inn,
      }));
      if (r.counterparty) setCps([r.counterparty]);
      if (r.duplicate) message.warning("Этот файл уже загружался ранее — используется сохранённая копия");
    } catch (e) { showErr(e); }
  };

  return (
    <Modal title={isEdit ? "Редактирование договора" : "Новый договор"} open={open} width={980} destroyOnHidden okText="Сохранить"
      onCancel={() => { setAnalysis(null); onClose(); }} onOk={() => form.submit()}>
      {!isEdit && (
        <>
          <DropUpload accept=".pdf,.docx,.txt,.jpg,.jpeg,.png,.tif,.tiff" onFile={onFile}
            hint="PDF, DOCX, скан (OCR: русский, узбекский, английский). Поля будут заполнены автоматически — проверьте их перед сохранением." />
          {analysis && (
            <Alert style={{ marginTop: 12 }} type={analysis.warning || analysis.type_warning || analysis.fields?.warnings?.length ? "warning" : "success"} showIcon
              message={`Распознано: ${analysis.doc_type_title || analysis.doc_type} · метод извлечения: ${analysis.file.extraction_method}`}
              description={<>{analysis.type_warning && <div>{analysis.type_warning}</div>}{analysis.warning}
                {(analysis.fields?.warnings || []).map((w: string, i: number) => <div key={i}>{w}</div>)}
                {analysis.extraction_error && <div>Ошибка извлечения: {analysis.extraction_error}</div>}</>} />
          )}
          <Divider />
        </>
      )}
      <Form form={form} layout="vertical" initialValues={toForm({ direction: "purchase", subject_type: "services", amount_type: "fixed", currency: "UZS", vat_included: true, status: "active", ...initial })}
        onFinish={async (v) => {
          try {
            const body = fromForm(v);
            const r = isEdit ? await api.put(`/contracts/${initial.id}`, body) : await api.post("/contracts", body);
            message.success("Договор сохранён"); setAnalysis(null); onSaved(r.data.id);
          } catch (e) { showErr(e); }
        }}>
        <Form.Item name="file_id" hidden><Input /></Form.Item>
        <Form.Item name="extracted" hidden><Input /></Form.Item>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="counterparty_id" label="Контрагент (из базы)">
              <Select showSearch allowClear filterOption={false} onSearch={searchCp} onFocus={() => searchCp("")}
                options={cps.map((c) => ({ value: c.id, label: `${c.name} · ${c.inn || ""}` }))} placeholder="Поиск по ИНН / наименованию" />
            </Form.Item>
          </Col>
          <Col span={6}><Form.Item name="counterparty_inn" label="…или ИНН нового контрагента"><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="counterparty_name" label="Наименование нового контрагента"><Input /></Form.Item></Col>
          <Col span={6}><Form.Item name="number" label="Номер договора" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={6}><Form.Item name="date" label="Дата"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="direction" label="Направление"><Select options={Object.entries(DIRECTIONS).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
          <Col span={6}><Form.Item name="subject_type" label="Вид"><Select options={Object.entries(meta.subject_types || {}).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
          <Col span={24}><Form.Item name="subject" label="Предмет договора"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={6}><Form.Item name="amount_type" label="Тип суммы"><Select options={Object.entries(meta.contract_amount_types || {}).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
          <Col span={6}><Form.Item name="amount" label="Сумма"><InputNumber style={{ width: "100%" }} min={0} step={1000} /></Form.Item></Col>
          <Col span={3}><Form.Item name="currency" label="Валюта"><Select options={["UZS", "USD", "EUR", "RUB", "CNY", "KZT"].map((v) => ({ value: v }))} /></Form.Item></Col>
          <Col span={3}><Form.Item name="vat_rate" label="НДС, %"><InputNumber style={{ width: "100%" }} min={0} max={100} /></Form.Item></Col>
          <Col span={6}><Form.Item name="vat_included" valuePropName="checked" label=" "><Checkbox>Сумма включает НДС</Checkbox></Form.Item></Col>
          <Col span={6}><Form.Item name="valid_from" label="Действует с"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="valid_to" label="Действует до"><DatePicker format="DD.MM.YYYY" style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="auto_prolongation" valuePropName="checked" label=" "><Checkbox>Автопролонгация</Checkbox></Form.Item></Col>
          <Col span={6}><Form.Item name="status" label="Статус"><Select options={[{ value: "active", label: "Действует" }, { value: "draft", label: "Проект" }, { value: "terminated", label: "Расторгнут" }]} /></Form.Item></Col>
          <Col span={15}><Form.Item name="payment_terms" label="Порядок оплаты"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={3}><Form.Item name="payment_days" label="Срок оплаты, дн."><InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
          <Col span={3}><Form.Item name="prepayment_percent" label="Предоплата, %"><InputNumber style={{ width: "100%" }} min={0} max={100} /></Form.Item></Col>
          <Col span={3}><Form.Item name="prepayment_days" label="Предоплата, дн." tooltip="Срок предоплаты в днях от даты договора"><InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
          <Col span={8}><Form.Item name="monthly_amount" label="Плата в месяц (аренда, абонентская плата)" tooltip="С НДС или без — как отмечено «Сумма включает НДС»">
            <InputNumber style={{ width: "100%" }} min={0} /></Form.Item></Col>
          <Col span={4}><Form.Item name="payment_day" label="Оплата до числа"><InputNumber style={{ width: "100%" }} min={1} max={31} /></Form.Item></Col>
          <Col span={6}><Form.Item name="payment_day_month" label="месяца"><Select allowClear options={[
            { value: "current", label: "текущего (аванс)" }, { value: "next", label: "следующего" }]} /></Form.Item></Col>
          <Col span={12}><Form.Item name="delivery_terms" label="Порядок поставки / оказания"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={12}><Form.Item name="acceptance_terms" label="Порядок приёмки (акты)"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={12}><Form.Item name="liability_terms" label="Ответственность"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={12}><Form.Item name="termination_terms" label="Расторжение"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={12}><Form.Item name="special_terms" label="Особые условия"><Input.TextArea rows={2} /></Form.Item></Col>
          <Col span={12}><Form.Item name="required_documents" label="Обязательные документы по договору">
            <Select mode="multiple" options={Object.entries(meta.required_doc_types || {}).map(([value, label]) => ({ value, label }))} /></Form.Item></Col>
        </Row>
      </Form>
    </Modal>
  );
}

export function Contracts() {
  const nav = useNavigate();
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [archived, setArchived] = useState(false);
  const [open, setOpen] = useState(false);
  const { data, loading, reload } = useLoad<any[]>("/contracts", { q: q || undefined, archived });
  return (
    <>
      <PageTitle title="Договоры" extra={<>
        <Input.Search placeholder="Номер, предмет, контрагент, ИНН" allowClear onSearch={setQ} style={{ width: 300 }} />
        <Checkbox checked={archived} onChange={(e) => setArchived(e.target.checked)}>Архив</Checkbox>
        {can("write") && <BatchUpload onDone={reload} />}
        {can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>Загрузить договор</Button>}
      </>} />
      <Table<any> rowKey="id" loading={loading} dataSource={data || []}
        onRow={(r) => ({ onClick: () => nav(`/contracts/${r.id}`), className: "clickable" })}
        columns={[
          { title: "Договор", render: (_, r) => <><b>№ {r.number} от {fmtDate(r.date)}</b>
            {r.status === "draft" && <Tag color="orange" style={{ marginLeft: 6 }}>Проект</Tag>}
            {r.status === "terminated" && <Tag style={{ marginLeft: 6 }}>расторгнут</Tag>}</> },
          { title: "Контрагент", render: (_, r) => <>{r.counterparty_name}<div style={{ fontSize: 12, color: "#888" }}>ИНН {r.counterparty_inn}</div></> },
          { title: "Предмет", dataIndex: "subject", ellipsis: true },
          { title: "Сумма (действующая)", align: "right", render: (_, r) => r.amount_type === "no_amount" || r.amount_type === "by_fact" ? <Tag>без суммы</Tag> : fmtMoney(r.effective_amount, r.currency) },
          { title: "Действует до", render: (_, r) => <>{fmtDate(r.effective_valid_to)} {r.is_expired && <Tag color="red">истёк</Tag>}</> },
          { title: "ДС", dataIndex: "supplements_count", width: 60 },
          { title: "Анализ", dataIndex: "analysis_status", width: 130, render: (s) => <StatusTag status={s} /> },
        ]} />
      <ContractForm open={open} onClose={() => setOpen(false)} onSaved={(id) => { setOpen(false); reload(); nav(`/contracts/${id}`); }} />
    </>
  );
}

const CAT_TITLES: Record<string, string> = {
  preamble: "Преамбула", subject: "Предмет", price: "Цена", payment: "Оплата", delivery: "Поставка/оказание", acceptance: "Приёмка",
  liability: "Ответственность", term: "Срок", termination: "Расторжение", force_majeure: "Форс-мажор", disputes: "Споры",
  requisites: "Реквизиты", other: "Прочее",
};

export function ContractCard() {
  const { id } = useParams();
  const { can, meta } = useAuth();
  const [onDate, setOnDate] = useState<string | undefined>();
  const { data, reload } = useLoad<any>(`/contracts/${id}`, { on_date: onDate });
  const [edit, setEdit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cmp, setCmp] = useState<any>(null);
  const [cmpSel, setCmpSel] = useState<number[]>([]);
  const [redOpen, setRedOpen] = useState(false);
  if (!data) return null;
  const c = data.contract;
  const t = data.effective_terms.terms;
  const an = c.analysis;

  const analyze = async (use_ai: boolean) => {
    setBusy(true);
    try {
      const r = (await api.post(`/contracts/${id}/analyze`, { use_ai })).data;
      if (r.ai_error) message.warning(r.ai_error, 8);
      reload();
    } catch (e) { showErr(e); } finally { setBusy(false); }
  };

  const compare = async () => {
    try { setCmp((await api.get(`/contracts/${id}/compare`, { params: { a: cmpSel[0], b: cmpSel[1] } })).data); } catch (e) { showErr(e); }
  };

  const limitTxt = c.amount_type === "no_amount" || c.amount_type === "by_fact" ? "не установлен (договор без суммы)" :
    `${fmtMoney(t.amount.value, c.currency)} · использовано ${fmtMoney(data.used_amount, c.currency)} · остаток ${fmtMoney((t.amount.value || 0) - data.used_amount, c.currency)}`;

  return (
    <>
      <PageTitle title={<>Договор № {c.number} от {fmtDate(c.date)} {c.archived_at && <Tag>архив</Tag>}</>} extra={<>
        {c.file_id && <Button icon={<FileSearchOutlined />} onClick={() => openFile(c.file_id)}>Файл договора</Button>}
        {can("write") && <Button icon={<EditOutlined />} onClick={() => setEdit(true)}>Изменить</Button>}
        {can("archive") && <ArchiveButton url={`/contracts/${id}/archive`} archived={!!c.archived_at} onDone={reload} />}
      </>} />
      {c.status === "draft" && (
        <Alert style={{ marginBottom: 16 }} type="warning" showIcon message="Договор в статусе «Проект» — не подтверждён"
          description={<>{(c.extracted?.warnings || []).map((w: string, i: number) => <div key={i}>{w}</div>)}
            <div>Проверьте поля по файлу договора. До подтверждения ЭСФ по этому договору получают предупреждение.</div></>}
          action={can("write") && <Button type="primary" onClick={async () => {
            try { await api.post(`/contracts/${id}/confirm`); message.success("Договор подтверждён"); reload(); } catch (e) { showErr(e); }
          }}>Подтвердить договор</Button>} />
      )}
      <Card size="small" style={{ marginBottom: 16 }}>
        <KV items={[
          ["Контрагент", data.counterparty ? <Link to={`/counterparties/${data.counterparty.id}`}>{data.counterparty.name} (ИНН {data.counterparty.inn})</Link> : "—"],
          ["Направление", DIRECTIONS[c.direction]], ["Предмет", t.subject.value], ["Лимит / сумма", limitTxt],
          ["Срок действия", <>{fmtDate(t.valid_to.value)} {c.auto_prolongation && <Tag>автопролонгация</Tag>}</>],
          ["Оплата", <>{t.payment_terms.value || "—"} {t.payment_days.value ? <Tag>{t.payment_days.value} дн.</Tag> : null}{c.prepayment_percent ? <Tag color="blue">предоплата {c.prepayment_percent}%{c.prepayment_days != null ? ` за ${c.prepayment_days} дн. от даты договора` : ""}</Tag> : null}</>],
          ...(t.monthly_amount?.value ? [["Плата в месяц", <>{fmtMoney(t.monthly_amount.value, c.currency)} {c.vat_included ? "с НДС" : "без НДС"}
            {c.payment_day ? <Tag>до {c.payment_day} числа {c.payment_day_month === "current" ? "текущего" : "следующего"} месяца</Tag> : null}</>] as [string, any]] : []),
        ]} />
      </Card>
      <Card>
        <Tabs items={[
          { key: "terms", label: "Действующие условия", children: (
            <>
              <Space style={{ marginBottom: 12 }}>
                <span>Условия на дату:</span>
                <DatePicker format="DD.MM.YYYY" onChange={(d) => setOnDate(toIso(d) || undefined)} placeholder="сегодня" />
              </Space>
              <Table<any> size="small" rowKey="f" pagination={false}
                dataSource={Object.entries(t).map(([f, v]: any) => ({ f, ...v }))}
                columns={[
                  { title: "Условие", dataIndex: "f", render: (f) => data.field_titles[f] || f },
                  { title: "Значение", dataIndex: "value", render: (v, r: any) => (r.f === "amount" ? fmtMoney(v) : r.f === "valid_to" ? fmtDate(v) : r.f === "amount_type" ? (meta.contract_amount_types?.[v] || v) : r.f === "monthly_amount" ? fmtMoney(v) : String(v ?? "—")) },
                  { title: "Источник", dataIndex: "source", render: (s, r: any) => (r.supplement_id ? <Tag color="blue">{s}</Tag> : s) },
                ]} />
              {!!data.effective_terms.future_supplements.length && (
                <Alert style={{ marginTop: 12 }} type="info" message={"Вступят в силу позже: " + data.effective_terms.future_supplements.map((s: any) => `${s.label} (с ${fmtDate(s.effective_from)})`).join("; ")} />
              )}
            </>) },
          { key: "an", label: <>Анализ договора {an && <StatusTag status={an.status} />}</>, children: (
            <>
              <Space style={{ marginBottom: 12 }}>
                {can("write") && <Button loading={busy} onClick={() => analyze(false)}>Повторить проверку</Button>}
                {can("write") && <Button loading={busy} icon={<RobotOutlined />} onClick={() => analyze(true)}>Проверка + AI-анализ рисков</Button>}
                {an && <Typography.Text type="secondary">Проверено: {fmtDate(an.analyzed_at)} · пунктов: {an.clauses_count}</Typography.Text>}
              </Space>
              {an?.findings?.length ? (
                <FindingsTable findings={an.findings.map((f: any, i: number) => ({ id: i, stage: 2, document_label: "", contract_clause: f.clause ? (String(f.clause).match(/^\d/) ? `п. ${f.clause}` : f.clause) : undefined, ...f }))} />
              ) : <Alert type="success" message="Замечаний по договору не выявлено" />}
            </>) },
          { key: "cl", label: `Пункты (${data.clauses.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.clauses} pagination={{ pageSize: 50 }}
              columns={[{ title: "П.", dataIndex: "number", width: 70 }, { title: "Раздел", dataIndex: "category", width: 140, render: (c) => <Tag>{CAT_TITLES[c] || c}</Tag> },
                { title: "Текст", dataIndex: "text", render: (v) => <div className="clause-text">{v}</div> }]} />) },
          { key: "sup", label: `Доп. соглашения (${data.supplements.length})`, children: (
            <>
              <Table<any> size="small" rowKey="id" dataSource={data.supplements} pagination={false}
                columns={[{ title: "ДС", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` }, { title: "В силе с", dataIndex: "effective_from", render: fmtDate },
                  { title: "Изменения", render: (_, r) => [r.new_amount && `сумма → ${fmtMoney(r.new_amount)}`, r.new_valid_to && `срок → ${fmtDate(r.new_valid_to)}`,
                    r.new_subject && "предмет", r.new_payment_terms && "оплата", r.new_payment_days && `срок оплаты → ${r.new_payment_days} дн.`, r.new_monthly_amount && `плата в месяц → ${fmtMoney(r.new_monthly_amount)}`, r.new_currency && `валюта → ${r.new_currency}`].filter(Boolean).join("; ") },
                  { title: "Статус", dataIndex: "status" }]} />
              <Typography.Title level={5} style={{ marginTop: 16 }}>История изменения условий</Typography.Title>
              <Table<any> size="small" rowKey="id" dataSource={data.term_changes} pagination={false}
                columns={[{ title: "С даты", dataIndex: "effective_from", render: fmtDate }, { title: "Условие", dataIndex: "field", render: (f) => data.field_titles[f] || f },
                  { title: "Было", dataIndex: "old_value" }, { title: "Стало", dataIndex: "new_value" }]} />
            </>) },
          { key: "spec", label: `Спецификации (${data.specifications.length})`, children: (
            <>
              <ContractPrices c={c} hasSpecs={data.specifications.length > 0} canWrite={can("write")} onChanged={reload} />
              <Table<any> size="small" rowKey="id" dataSource={data.specifications} pagination={false}
                expandable={{ expandedRowRender: (s) => <Table<any> size="small" rowKey="id" pagination={false} dataSource={s.items} columns={SPEC_ITEM_COLUMNS} /> }}
                columns={[{ title: "Спецификация", render: (_, r) => <>№ {r.number} от {fmtDate(r.date)} {vatTag(r.prices_include_vat)}</> },
                  { title: "Сумма", dataIndex: "total_amount", render: (v, r) => fmtMoney(v, r.currency) }, { title: "Срок поставки", dataIndex: "delivery_date", render: fmtDate }]} />
            </>) },
          { key: "red", label: `Редакции (${data.redactions.length})`, children: (
            <>
              <Space style={{ marginBottom: 12 }}>
                {can("write") && <Button icon={<PlusOutlined />} onClick={() => setRedOpen(true)}>Загрузить редакцию</Button>}
                <Button icon={<SwapOutlined />} disabled={cmpSel.length !== 2} onClick={compare}>Сравнить выбранные</Button>
              </Space>
              <Table<any> size="small" rowKey="id" dataSource={data.redactions} pagination={false}
                rowSelection={{ selectedRowKeys: cmpSel, onChange: (k) => setCmpSel((k as number[]).slice(-2)) }}
                columns={[{ title: "Редакция", dataIndex: "label" }, { title: "Загружена", dataIndex: "created_at", render: fmtDateTime },
                  { title: "Файл", dataIndex: "file_id", render: (f) => f && <a onClick={() => openFile(f)}>открыть</a> }]} />
              {cmp && <CompareView cmp={cmp} />}
            </>) },
          ...(t.monthly_amount?.value ? [{ key: "monthly", label: "Помесячно", children: <MonthlyTab id={Number(id)} /> }] : []),
          { key: "ops", label: `Операции (${data.invoices.length} ЭСФ)`, children: (
            <>
              <Table<any> size="small" rowKey="id" dataSource={data.invoices} pagination={false}
                columns={[{ title: "ЭСФ", render: (_, r) => <Link to={`/invoices/${r.id}`}>№ {r.number} от {fmtDate(r.date)}</Link> },
                  { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) }, { title: "Проверка", dataIndex: "verification_status", render: (s) => <StatusTag status={s} /> }]} />
              <Typography.Title level={5} style={{ marginTop: 16 }}>Первичные документы</Typography.Title>
              <Table<any> size="small" rowKey="id" dataSource={data.primary_documents} pagination={false}
                columns={[{ title: "Документ", render: (_, r) => `№ ${r.number} от ${fmtDate(r.date)}` }, { title: "Тип", dataIndex: "doc_type", render: (t) => meta.primary_doc_types?.[t] || t }, { title: "Сумма", dataIndex: "total_amount", render: (v) => fmtMoney(v) }]} />
              <Typography.Title level={5} style={{ marginTop: 16 }}>Платежи</Typography.Title>
              <Table<any> size="small" rowKey="id" dataSource={data.payments} pagination={false}
                columns={[{ title: "Платёж", render: (_, r) => `№ ${r.number || "б/н"} от ${fmtDate(r.date)}` }, { title: "Сумма", dataIndex: "amount", render: (v) => fmtMoney(v) }, { title: "Назначение", dataIndex: "purpose" }]} />
            </>) },
        ]} />
      </Card>
      <ContractForm open={edit} initial={{ ...c, counterparty_id: c.counterparty_id }} onClose={() => setEdit(false)} onSaved={() => { setEdit(false); reload(); }} />
      <RedactionModal open={redOpen} contractId={Number(id)} onClose={() => setRedOpen(false)} onDone={() => { setRedOpen(false); reload(); }} />
    </>
  );
}

/** Цены, найденные в таблицах файла договора: предложение создать спецификацию (сохраняет бухгалтер после проверки). */
function ContractPrices({ c, hasSpecs, canWrite, onChanged }: { c: any; hasSpecs: boolean; canWrite: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const p = c.extracted?.prices;
  const rescan = async () => {
    setBusy(true);
    try {
      const r = (await api.post(`/contracts/${c.id}/prices/scan`)).data;
      message.info(r.prices?.items?.length ? `Найдено позиций: ${r.prices.items.length}` : "Таблица цен в договоре не найдена");
      onChanged();
    } catch (e) { showErr(e); } finally { setBusy(false); }
  };
  return (
    <div style={{ marginBottom: 12 }}>
      {p?.items?.length ? (
        <Alert type={hasSpecs ? "info" : "warning"} showIcon style={{ marginBottom: 8 }}
          message={`В договоре найдена таблица цен: ${p.items.length} поз. (${p.sources}${p.prices_include_vat === true ? ", цены с НДС" : p.prices_include_vat === false ? ", цены без НДС" : ""})`}
          description={<>
            <Table<any> size="small" rowKey={(r) => r.name + r.price} pagination={false} dataSource={p.items} columns={SPEC_ITEM_COLUMNS.slice(0, 5)} />
            {!hasSpecs && <div style={{ marginTop: 8 }}>Пока спецификация не создана, цены ЭСФ с договором не сравниваются.</div>}
          </>}
          action={canWrite && <Button type="primary" onClick={() => setOpen(true)}>Создать спецификацию</Button>} />
      ) : null}
      {canWrite && c.file_id && <Button size="small" loading={busy} onClick={rescan}>Найти цены в файле договора</Button>}
      <SpecForm open={open} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); onChanged(); }}
        note="Позиции взяты из таблицы договора — проверьте наименования, количество, цены и признак НДС перед сохранением."
        initial={{ contract_id: c.id, number: "Цены договора", date: c.date, currency: c.currency, file_id: c.file_id,
          prices_include_vat: p?.prices_include_vat, items: p?.items }} />
    </div>
  );
}

const MONTH_STATUS: Record<string, [string, string]> = {
  ok: ["green", "совпадает"], mismatch: ["orange", "расхождение"], no_invoice: ["default", "нет ЭСФ"],
};

function MonthlyTab({ id }: { id: number }) {
  const { data } = useLoad<any>(`/contracts/${id}/monthly`);
  if (!data) return null;
  if (!data.months.length) return <Typography.Text type="secondary">{data.reason || "Нет месяцев для сверки"}</Typography.Text>;
  return (
    <Table<any> size="small" rowKey="period" dataSource={data.months} pagination={false}
      columns={[
        { title: "Месяц", dataIndex: "period", render: (v, r) => <>{v}{r.partial && <Tag style={{ marginLeft: 6 }}>{r.days} дн.</Tag>}</> },
        { title: `По договору (${data.vat_included ? "с НДС" : "без НДС"})`, align: "right",
          render: (_, r) => <span title={r.source}>{r.expected_options.map((x: number) => fmtMoney(x)).join(" / ")}</span> },
        { title: "ЭСФ", render: (_, r) => r.invoices.map((i: any) => <div key={i.id}><Link to={`/invoices/${i.id}`}>№ {i.number} от {fmtDate(i.date)}</Link></div>) },
        { title: "Выставлено", dataIndex: "billed", align: "right", render: (v, r) => (r.invoices.length ? fmtMoney(v) : "—") },
        { title: "Разница", dataIndex: "difference", align: "right", render: (v) => (v ? <span style={{ color: "#d4380d" }}>{fmtMoney(v)}</span> : "—") },
        { title: "Сверка", dataIndex: "status", render: (s) => <Tag color={MONTH_STATUS[s][0]}>{MONTH_STATUS[s][1]}</Tag> },
        { title: "Оплатить до", dataIndex: "due_date", render: (v, r) => <>{fmtDate(v)}{r.overdue && <Tag color="red" style={{ marginLeft: 6 }}>просрочено</Tag>}</> },
        { title: "Оплачено", dataIndex: "paid", align: "right", render: (v) => fmtMoney(v) },
      ]} />
  );
}

function RedactionModal({ open, contractId, onClose, onDone }: { open: boolean; contractId: number; onClose: () => void; onDone: () => void }) {
  const [label, setLabel] = useState("Новая редакция");
  return (
    <Modal title="Новая редакция договора" open={open} onCancel={onClose} footer={null} destroyOnHidden>
      <Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Название редакции" style={{ marginBottom: 12 }} />
      <DropUpload accept=".pdf,.docx,.txt,.jpg,.png" onFile={async (file) => {
        try {
          const r = (await api.post("/files/analyze", formData(file, { kind: "contract" }))).data;
          await api.post(`/contracts/${contractId}/redactions`, { label, file_id: r.file.id });
          message.success("Редакция добавлена"); onDone();
        } catch (e) { showErr(e); }
      }} />
    </Modal>
  );
}

function CompareView({ cmp }: { cmp: any }) {
  const sig = new Set(cmp.significant);
  return (
    <Card size="small" style={{ marginTop: 16 }} title={`Сравнение: «${cmp.a.label}» → «${cmp.b.label}»`}>
      {!cmp.changed.length && !cmp.added.length && !cmp.removed.length && <Alert type="success" message="Различий в тексте не найдено" />}
      {cmp.changed.map((x: any) => (
        <div key={x.clause} style={{ marginBottom: 12 }}>
          <b>п. {x.clause}</b> {sig.has(x.clause) && <Tag color="red">существенное условие</Tag>}
          <div className="clause-text">{x.diff.map((d: any, i: number) => <span key={i} className={d.op === "del" ? "diff-del" : d.op === "ins" ? "diff-ins" : ""}>{d.text} </span>)}</div>
        </div>
      ))}
      {cmp.added.map((x: any) => <div key={"a" + x.clause}><Tag color="green">добавлен п. {x.clause}</Tag> <span className="clause-text">{x.new}</span></div>)}
      {cmp.removed.map((x: any) => <div key={"r" + x.clause}><Tag color="red">удалён п. {x.clause}</Tag> <span className="clause-text">{x.old}</span></div>)}
    </Card>
  );
}
