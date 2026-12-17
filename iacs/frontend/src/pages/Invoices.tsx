import { useState } from "react";
import { Alert, Button, Card, Checkbox, Col, DatePicker, Divider, Empty, Form, Input, InputNumber, List, Modal, Popconfirm, Radio, Row, Select, Space, Table, Tabs, Tag, Tooltip, Typography, message } from "antd";
import { CheckCircleOutlined, FilePdfOutlined, FileSearchOutlined, LinkOutlined, PlusOutlined, RobotOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, download, openFile, showErr } from "../api";
import { ArchiveButton, DropUpload, Finding, FindingsTable, KV, PageTitle, formData, useLoad } from "../components/common";
import ContractSelect from "../components/ContractSelect";
import InvoiceForm from "../components/InvoiceForm";
import { fmtDate, fmtDateTime, fmtMoney, STATUS_COLORS, StatusTag, toIso } from "../utils";
import { useAuth } from "../auth";

export function Invoices() {
  const nav = useNavigate();
  const { can, meta } = useAuth();
  const [sp] = useSearchParams();
  const [filters, setFilters] = useState<any>({ status: sp.get("status") || undefined, no_contract: sp.get("no_contract") === "1" || undefined, direction: "in" });
  const { data, loading, reload } = useLoad<any[]>("/invoices", filters);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [proposal, setProposal] = useState<any>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [checking, setChecking] = useState(false);

  const onFile = async (file: File) => {
    try {
      const r = (await api.post("/invoices/upload", formData(file))).data;
      if (r.mode === "created") {
        setUploadOpen(false);
        if (r.errors?.length) message.warning(r.errors.map((e: any) => e.error).join("; "), 8);
        const id = r.invoice_ids?.[0];
        if (id) {
          message.loading({ content: "ЭСФ загружена, выполняется проверка…", key: "v" });
          await api.post(`/invoices/${id}/verify`, { use_ai: false });
          message.success({ content: "Проверка выполнена", key: "v" });
          nav(`/invoices/${id}`);
        } else reload();
      } else {
        setUploadOpen(false); setProposal(r); setFormOpen(true);
      }
    } catch (e) { showErr(e); }
  };

  return (
    <>
      <PageTitle title="Электронные счета-фактуры" extra={<>
        {can("write") && <Button loading={checking} icon={<SafetyCertificateOutlined />} onClick={async () => {
          setChecking(true);
          try { const r = (await api.post("/invoices/verify-pending")).data; message.success(`Проверено ЭСФ: ${r.checked}`); reload(); } catch (e) { showErr(e); } finally { setChecking(false); }
        }}>Проверить новые и изменённые</Button>}
        {can("write") && <Button onClick={() => { setProposal(null); setFormOpen(true); }}>Ввести вручную</Button>}
        {can("write") && <Button type="primary" icon={<PlusOutlined />} onClick={() => setUploadOpen(true)}>Загрузить ЭСФ</Button>}
      </>} />
      <Card size="small" style={{ marginBottom: 12 }}>
        <Space wrap>
          <Radio.Group value={filters.direction} onChange={(e) => setFilters({ ...filters, direction: e.target.value })}
            options={[{ value: "in", label: "Входящие" }, { value: "out", label: "Исходящие" }]} optionType="button" />
          <Input.Search placeholder="№ ЭСФ, ИНН, продавец, № договора" allowClear style={{ width: 280 }} onSearch={(q) => setFilters({ ...filters, q: q || undefined })} />
          <Select allowClear placeholder="Статус проверки" style={{ width: 220 }} mode="multiple" value={filters.status ? filters.status.split(",") : []}
            onChange={(v: string[]) => setFilters({ ...filters, status: v.length ? v.join(",") : undefined })}
            options={Object.entries(meta.verification_statuses || {}).map(([value, label]) => ({ value, label }))} />
          <Checkbox checked={!!filters.no_contract} onChange={(e) => setFilters({ ...filters, no_contract: e.target.checked || undefined })}>Без договора</Checkbox>
          <DatePicker.RangePicker format="DD.MM.YYYY" onChange={(r) => setFilters({ ...filters, date_from: toIso(r?.[0]) || undefined, date_to: toIso(r?.[1]) || undefined })} />
          <InputNumber placeholder="Сумма" style={{ width: 160 }} onChange={(v) => setFilters({ ...filters, amount: v || undefined })} />
        </Space>
      </Card>
      <Table<any> rowKey="id" loading={loading} dataSource={data || []} size="middle"
        onRow={(r) => ({ onClick: () => nav(`/invoices/${r.id}`), className: "clickable" })}
        columns={[
          { title: "ЭСФ", render: (_, r) => <><b>№ {r.number}</b> от {fmtDate(r.date)} {r.kind !== "standard" && <Tag>{r.kind === "corrective" ? "исправл." : "доп."}</Tag>}</> },
          { title: "Контрагент", render: (_, r) => <>{r.counterparty_name || r.seller_name}<div style={{ fontSize: 12, color: "#888" }}>ИНН {r.direction === "in" ? r.seller_inn : r.buyer_inn}</div></> },
          { title: "Договор", dataIndex: "contract_label", render: (v, r) => v || (r.contract_number ? <Tag color="orange">№ {r.contract_number} — не найден</Tag> : <Tag color="orange">нет</Tag>) },
          { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v, r) => fmtMoney(v, r.currency) },
          { title: "НДС", dataIndex: "vat_amount", align: "right", render: (v) => fmtMoney(v) },
          { title: "Оплачено", dataIndex: "paid", align: "right", render: (v) => fmtMoney(v) },
          { title: "ЭСФ-статус", dataIndex: "esf_status", render: (s) => meta.esf_statuses?.[s] || s },
          { title: "Проверка", dataIndex: "verification_status", render: (s, r: any) => <><StatusTag status={s} />{r.needs_recheck && <Tooltip title={r.recheck_reason}><Tag color="gold">перепроверить</Tag></Tooltip>}</> },
          { title: "Решение", dataIndex: "decision_status", render: (s) => (s ? <Tag color="blue">{meta.decisions?.[s]}</Tag> : "—") },
        ]} />
      <Modal title="Загрузка ЭСФ" open={uploadOpen} onCancel={() => setUploadOpen(false)} footer={null} destroyOnHidden width={640}>
        <DropUpload accept=".json,.pdf,.jpg,.jpeg,.png,.tif,.tiff,.txt" onFile={onFile}
          hint="JSON из soliq.uz / Didox — создаётся сразу и проверяется. PDF или скан — данные распознаются и показываются для проверки перед сохранением." />
        <Typography.Paragraph type="secondary" style={{ marginTop: 12 }}>
          Реестр ЭСФ из Didox (Excel) загружается в разделе «Импорт».
        </Typography.Paragraph>
      </Modal>
      <InvoiceForm open={formOpen} proposal={proposal} onClose={() => setFormOpen(false)} onSaved={async (id) => {
        setFormOpen(false);
        try { await api.post(`/invoices/${id}/verify`, { use_ai: false }); } catch { /* проверку можно выполнить из карточки */ }
        nav(`/invoices/${id}`);
      }} />
    </>
  );
}

function ResolveModal({ finding, onClose, onDone }: { finding: Finding | null; onClose: () => void; onDone: () => void }) {
  const [form] = Form.useForm();
  return (
    <Modal title={finding ? `Замечание: ${finding.title}` : ""} open={!!finding} onCancel={onClose} onOk={() => form.submit()} destroyOnHidden>
      <Form form={form} layout="vertical" initialValues={{ resolution_status: finding?.resolution_status || "resolved" }} onFinish={async (v) => {
        try { await api.post(`/findings/${finding!.id}/resolve`, v); message.success("Сохранено"); onDone(); } catch (e) { showErr(e); }
      }}>
        <Form.Item name="resolution_status" label="Статус">
          <Radio.Group options={[{ value: "resolved", label: "Устранено" }, { value: "accepted", label: "Риск принят" }, { value: "open", label: "Открыто" }]} />
        </Form.Item>
        <Form.Item name="comment" label="Комментарий"><Input.TextArea rows={3} /></Form.Item>
      </Form>
    </Modal>
  );
}

function DecisionBlock({ inv, run, decisions, onDone }: { inv: any; run: any; decisions: any[]; onDone: () => void }) {
  const { can, meta } = useAuth();
  const [form] = Form.useForm();
  const critical = run && ["orange", "red"].includes(run.overall_status);
  const allowed = critical ? can("decide_critical") : can("write");
  const options = Object.entries(meta.decisions || {}).filter(([k]) => !(run?.overall_status === "red" && k === "accept"));
  return (
    <Card size="small" title="Решение бухгалтера" style={{ marginTop: 16 }}>
      {decisions.length > 0 && (
        <List size="small" dataSource={decisions} style={{ marginBottom: 12 }} renderItem={(d: any) => (
          <List.Item><Space direction="vertical" size={0}>
            <span><Tag color="blue">{d.decision_title}</Tag> {fmtDateTime(d.decided_at)} · {d.decided_by_name} · по проверке со статусом <StatusTag status={d.run_status} /></span>
            {d.comment && <Typography.Text type="secondary">{d.comment}</Typography.Text>}
          </Space></List.Item>)} />
      )}
      {!run ? <Alert type="info" message="Сначала выполните проверку" /> : !allowed ? (
        <Alert type="warning" message={critical ? "Статус проверки ОРАНЖЕВЫЙ/КРАСНЫЙ — решение принимает главный бухгалтер" : "Недостаточно прав для принятия решения"} />
      ) : (
        <Form form={form} layout="inline" onFinish={async (v) => {
          try { await api.post(`/invoices/${inv.id}/decision`, v); message.success("Решение зафиксировано в журнале"); form.resetFields(); onDone(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="decision" rules={[{ required: true, message: "выберите решение" }]}>
            <Select style={{ width: 300 }} placeholder="Решение" options={options.map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="comment" rules={critical ? [{ required: true, min: 10, message: "обоснование (не менее 10 символов)" }] : []} style={{ flex: 1 }}>
            <Input placeholder={critical ? "Обоснование решения (обязательно)" : "Комментарий"} />
          </Form.Item>
          <Button type="primary" htmlType="submit" icon={<CheckCircleOutlined />}>Зафиксировать</Button>
        </Form>
      )}
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
        Система не принимает и не отклоняет ЭСФ автоматически. Решение и его автор фиксируются в неизменяемом журнале.
      </Typography.Paragraph>
    </Card>
  );
}

function LinkPrimaryModal({ inv, open, onClose, onDone }: { inv: any; open: boolean; onClose: () => void; onDone: () => void }) {
  const { data } = useLoad<any[]>(open && inv.counterparty_id ? "/primary-documents" : null, { counterparty_id: inv.counterparty_id });
  return (
    <Modal title="Связать первичный документ" open={open} onCancel={onClose} footer={null} width={760} destroyOnHidden>
      {!inv.counterparty_id ? <Alert type="warning" message="Сначала укажите контрагента" /> : (
        <Table<any> size="small" rowKey="id" dataSource={data || []} pagination={false}
          columns={[{ title: "Документ", render: (_, r) => `${r.doc_type_title || r.doc_type} № ${r.number} от ${fmtDate(r.date)}` },
            { title: "Сумма", dataIndex: "total_amount", align: "right", render: (v) => fmtMoney(v) },
            { title: "", render: (_, r) => <Button size="small" onClick={async () => {
              try { await api.post(`/invoices/${inv.id}/primary-links`, { primary_document_id: r.id }); message.success("Связано"); onDone(); } catch (e) { showErr(e); }
            }}>Связать</Button> }]} />
      )}
    </Modal>
  );
}

export function InvoiceCard() {
  const { id } = useParams();
  const { can, meta } = useAuth();
  const { data, reload } = useLoad<any>(`/invoices/${id}`);
  const [busy, setBusy] = useState(false);
  const [useAi, setUseAi] = useState(false);
  const [resolve, setResolve] = useState<Finding | null>(null);
  const [linkOpen, setLinkOpen] = useState(false);
  const [editLinks, setEditLinks] = useState(false);
  const [newContract, setNewContract] = useState<number | undefined>();
  if (!data) return null;
  const inv = data.invoice;
  const run = data.latest_run;

  const verify = async () => {
    setBusy(true);
    try {
      await api.post(`/invoices/${id}/verify`, { use_ai: useAi });
      message.success("Проверка выполнена");
      reload();
    } catch (e) { showErr(e); } finally { setBusy(false); }
  };

  const ctxData = run?.context || {};
  return (
    <>
      <PageTitle title={<>ЭСФ № {inv.number} от {fmtDate(inv.date)} <StatusTag status={inv.verification_status} />
        {inv.decision_status && <Tag color="blue">{meta.decisions?.[inv.decision_status]}</Tag>}{inv.archived_at && <Tag>архив</Tag>}</>}
        extra={<>
          {inv.file_id && <Button icon={<FileSearchOutlined />} onClick={() => openFile(inv.file_id)}>Исходный файл</Button>}
          {can("write") && <Checkbox checked={useAi} onChange={(e) => setUseAi(e.target.checked)}><RobotOutlined /> с AI-анализом</Checkbox>}
          {can("write") && <Button type="primary" loading={busy} icon={<SafetyCertificateOutlined />} onClick={verify}>{run ? "Проверить повторно" : "Проверить операцию"}</Button>}
          {run && <Button icon={<FilePdfOutlined />} onClick={() => download(`/verification-runs/${run.id}/pdf`, undefined, "zaklyuchenie.pdf")}>Заключение PDF</Button>}
          {can("archive") && <ArchiveButton url={`/invoices/${id}/archive`} archived={!!inv.archived_at} onDone={reload} />}
        </>} />
      {inv.needs_recheck && run && <Alert type="warning" showIcon style={{ marginBottom: 12 }}
        message="Заключение устарело — нужна повторная проверка"
        description={`${inv.recheck_reason || "Документы контрагента изменились после проверки"}. Нажмите «Проверить повторно».`} />}
      {inv.direction === "in" && inv.esf_status === "unsigned" && !inv.archived_at && <Alert type="info" showIcon style={{ marginBottom: 12 }}
        message="ЭСФ ожидает подписи покупателя в Didox"
        description={<>Пока ЭСФ не подписана, НДС по ней к зачёту не принимается. Сверьте её с этим заключением и подпишите или отклоните в Didox/my.soliq.uz —
          система сама ЭСФ не подписывает и не отклоняет. После этого загрузите свежий реестр или архив Didox: статус обновится, ЭСФ будет помечена «перепроверить».
          Все ЭСФ, ожидающие подписи, — <Link to="/verification?tab=sign">в очереди на подпись</Link>.</>} />}
      <Row gutter={16}>
        <Col xs={24} xl={10}>
          <Card size="small" title="Документ">
            <KV column={1} items={[
              ["Продавец", <>{inv.seller_name} · ИНН {inv.seller_inn}</>], ["Покупатель", <>{inv.buyer_name || "—"} · ИНН {inv.buyer_inn}</>],
              ["Контрагент в базе", inv.counterparty_id ? <Link to={`/counterparties/${inv.counterparty_id}`}>{inv.counterparty_name}</Link> : <Tag color="orange">не определён</Tag>],
              ["Договор", <Space wrap>
                {inv.contract_id ? <Link to={`/contracts/${inv.contract_id}`}>{inv.contract_label}</Link> : <Tag color="orange">не найден в базе</Tag>}
                {inv.contract_link_method && <Tag>{{ auto: "найден автоматически", manual: "выбран вручную", number: "по номеру", number_date: "по номеру и дате", single: "единственный договор", weak: "слабая связь" }[inv.contract_link_method as string] || inv.contract_link_method}</Tag>}
                {can("write") && <a onClick={() => setEditLinks(true)}>изменить</a>}
              </Space>],
              ["Договор в ЭСФ", inv.contract_number ? `№ ${inv.contract_number} от ${fmtDate(inv.contract_date)}` : "не указан"],
              ["Сумма", <b>{fmtMoney(inv.total_amount, inv.currency)}</b>], ["Без НДС / НДС", `${fmtMoney(inv.amount_without_vat)} / ${fmtMoney(inv.vat_amount)}`],
              ["Оплачено", fmtMoney(inv.paid)], ["Статус в системе ЭСФ", meta.esf_statuses?.[inv.esf_status]], ["Источник", meta.invoice_sources?.[inv.source] || inv.source],
            ]} />
          </Card>
        </Col>
        <Col xs={24} xl={14}>
          <Card size="small" title="Заключение" extra={run && <Typography.Text type="secondary">{fmtDateTime(run.run_at)} · {run.run_by_name}{run.ai_used && " · с AI"}</Typography.Text>}>
            {!run ? <Empty description="Операция ещё не проверялась" /> : (
              <>
                <div style={{ borderLeft: `6px solid ${STATUS_COLORS[run.overall_status]}`, paddingLeft: 12 }}>
                  <div className="conclusion">{run.conclusion}</div>
                </div>
                <Divider style={{ margin: "12px 0" }} />
                <Typography.Text strong>Бухгалтерский учёт: </Typography.Text><span className="conclusion">{run.accounting_conclusion}</span>
                <div style={{ marginTop: 8 }}><Typography.Text strong>Налоговый учёт: </Typography.Text><span className="conclusion">{run.tax_conclusion}</span></div>
              </>
            )}
          </Card>
        </Col>
      </Row>
      <Card style={{ marginTop: 16 }}>
        <Tabs items={[
          { key: "f", label: `Замечания (${run?.findings?.filter((f: any) => f.severity !== "info").length ?? 0})`, children: run ? (
            <FindingsTable findings={run.findings} onResolve={can("write") || can("decide_critical") ? setResolve : undefined} />) : <Empty /> },
          { key: "ok", label: "Пройденные проверки", children: (
            ctxData.passed ? Object.entries(ctxData.passed).map(([stage, items]: any) => (
              <div key={stage} style={{ marginBottom: 12 }}><b>{stage}</b>
                <ul style={{ margin: 0 }}>{items.map((t: string, i: number) => <li key={i}><CheckCircleOutlined style={{ color: "#389e0d" }} /> {t}</li>)}</ul></div>
            )) : <Empty />) },
          { key: "items", label: `Строки (${data.items.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.items} pagination={false}
              columns={[{ title: "№", dataIndex: "position", width: 50 }, { title: "Наименование", dataIndex: "name" }, { title: "ИКПУ", dataIndex: "catalog_code" },
                { title: "Ед.", dataIndex: "unit" }, { title: "Кол-во", dataIndex: "quantity" }, { title: "Цена", dataIndex: "price", render: (v) => fmtMoney(v) },
                { title: "Стоимость", dataIndex: "amount", render: (v) => fmtMoney(v) }, { title: "НДС %", dataIndex: "vat_rate" },
                { title: "НДС", dataIndex: "vat_amount", render: (v) => fmtMoney(v) }, { title: "С НДС", dataIndex: "total", render: (v) => fmtMoney(v) }]} />) },
          { key: "prim", label: `Первичные документы (${data.primary_links.length})`, children: (
            <>
              {can("write") && <Button icon={<LinkOutlined />} style={{ marginBottom: 12 }} onClick={() => setLinkOpen(true)}>Связать документ</Button>}
              <Table<any> size="small" rowKey="id" dataSource={data.primary_links} pagination={false}
                columns={[{ title: "Документ", render: (_, r) => r.document.label }, { title: "Сумма", render: (_, r) => fmtMoney(r.document.total_amount) },
                  { title: "Подписан", render: (_, r) => (r.document.signed ? "да" : <Tag color="orange">нет</Tag>) },
                  { title: "Связь", dataIndex: "method", render: (m) => <Tag>{m === "auto" ? "автоматически" : "вручную"}</Tag> },
                  { title: "", render: (_, r) => can("write") && <Popconfirm title="Убрать связь?" onConfirm={async () => {
                    try { await api.delete(`/invoices/${id}/primary-links/${r.id}`); reload(); } catch (e) { showErr(e); }
                  }}><a>убрать</a></Popconfirm> }]} />
            </>) },
          { key: "pay", label: `Оплата (${data.allocations.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.allocations} pagination={false}
              columns={[{ title: "Платёж", render: (_, a) => `№ ${a.payment.number || "б/н"} от ${fmtDate(a.payment.date)}` }, { title: "Назначение", render: (_, a) => a.payment.purpose },
                { title: "Разнесено", dataIndex: "amount", align: "right", render: (v) => fmtMoney(v) },
                { title: "Статус", render: (_, a) => a.payment.archived_at ? <Tag>платёж в архиве</Tag> : a.confirmed ? <Tag color="green">подтверждено</Tag> : <Tag color="gold">предложено системой</Tag> },
                { title: "", render: (_, a) => can("write") && !a.confirmed && <a onClick={async () => { try { await api.post(`/allocations/${a.id}/confirm`); reload(); } catch (e) { showErr(e); } }}>подтвердить</a> }]} />) },
          { key: "hist", label: `История проверок (${data.runs.length})`, children: (
            <Table<any> size="small" rowKey="id" dataSource={data.runs} pagination={false}
              columns={[{ title: "Дата", dataIndex: "run_at", render: fmtDateTime }, { title: "Кто", dataIndex: "run_by" },
                { title: "Статус", dataIndex: "overall_status", render: (s) => <StatusTag status={s} /> }, { title: "AI", dataIndex: "ai_used", render: (v) => (v ? "да" : "") },
                { title: "", render: (_, r) => <a onClick={() => download(`/verification-runs/${r.id}/pdf`, undefined, "zaklyuchenie.pdf")}>PDF</a> }]} />) },
        ]} />
      </Card>
      <DecisionBlock inv={inv} run={run} decisions={data.decisions} onDone={reload} />
      <ResolveModal finding={resolve} onClose={() => setResolve(null)} onDone={() => { setResolve(null); reload(); }} />
      <LinkPrimaryModal inv={inv} open={linkOpen} onClose={() => setLinkOpen(false)} onDone={() => { setLinkOpen(false); reload(); }} />
      <Modal title="Договор для ЭСФ" open={editLinks} onCancel={() => setEditLinks(false)} destroyOnHidden okText="Сохранить" onOk={async () => {
        try { await api.put(`/invoices/${id}/links`, { contract_id: newContract ?? 0 }); message.success("Связь изменена — выполните проверку повторно"); setEditLinks(false); reload(); } catch (e) { showErr(e); }
      }}>
        {data.contract_candidates.length > 0 && (
          <Alert style={{ marginBottom: 12 }} type="info" message={"Договоры этого контрагента: " + data.contract_candidates.map((c: any) => c.label).join("; ")} />
        )}
        <ContractSelect counterpartyId={inv.counterparty_id || undefined} value={newContract ?? inv.contract_id} onChange={setNewContract} style={{ width: "100%" }} />
        <Typography.Paragraph type="secondary" style={{ marginTop: 8 }}>Очистите поле, чтобы убрать связь с договором. Выбор пользователя имеет приоритет над автоматическим поиском.</Typography.Paragraph>
      </Modal>
    </>
  );
}
