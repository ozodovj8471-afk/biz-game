import { useState } from "react";
import { Alert, Card, Col, Input, Radio, Row, Table, Tag, Typography } from "antd";
import { api, showErr } from "../api";
import { DropUpload, PageTitle, formData, useLoad } from "../components/common";
import { fmtDateTime } from "../utils";
import { useAuth } from "../auth";

const HINTS: Record<string, string> = {
  didox_registry: "Выгрузка «Реестр документов» из Didox (Excel/CSV). Колонки распознаются по заголовкам: номер, дата, ИНН продавца/покупателя, договор, суммы, статус. Повторный импорт обновляет статусы существующих ЭСФ.",
  esf_json: "JSON-документ ЭСФ из soliq.uz / Didox (один документ или массив). Сохраняются все товарные строки.",
  bank_statement: "Выписка банка в Excel/CSV: дата, номер, ИНН, наименование, дебет/кредит (или сумма со знаком), назначение. Дубликаты пропускаются.",
  counterparties: "Справочник контрагентов из 1С (Excel): наименование, ИНН, реквизиты. Существующие карточки дополняются, а не перезаписываются.",
  contracts: "Справочник договоров из 1С (Excel): номер, дата, ИНН контрагента, сумма, валюта, срок, предмет.",
  osv: "ОСВ по счёту 6010 в разрезе контрагентов из 1С (Excel). Используется в отчёте «Сверка задолженности с ОСВ».",
};

export default function Imports() {
  const { meta, can } = useAuth();
  const [kind, setKind] = useState("didox_registry");
  const [period, setPeriod] = useState("");
  const [result, setResult] = useState<any>(null);
  const { data, reload } = useLoad<any>("/imports");
  return (
    <>
      <PageTitle title="Импорт данных" />
      <Alert type="info" showIcon style={{ marginBottom: 16 }}
        message="Интеграция через файлы выгрузки"
        description="Прямое подключение к API Didox требует партнёрского доступа, к 1С 8.3 — публикации OData-сервиса базы. До их настройки используются штатные выгрузки Excel/JSON — данные не имитируются." />
      <Row gutter={16}>
        <Col span={10}>
          <Card size="small" title="Тип данных">
            <Radio.Group value={kind} onChange={(e) => { setKind(e.target.value); setResult(null); }} style={{ display: "flex", flexDirection: "column", gap: 8 }}
              options={Object.entries(meta.import_kinds || {}).map(([value, label]) => ({ value, label }))} />
          </Card>
        </Col>
        <Col span={14}>
          <Card size="small" title={meta.import_kinds?.[kind]}>
            <Typography.Paragraph type="secondary">{HINTS[kind]}</Typography.Paragraph>
            {kind === "osv" && <Input placeholder="Период ГГГГ-ММ, например 2026-03" value={period} onChange={(e) => setPeriod(e.target.value)} style={{ marginBottom: 12, width: 300 }} />}
            <DropUpload disabled={!can("write")} accept={kind === "esf_json" ? ".json" : ".xlsx,.xls,.csv"} onFile={async (file) => {
              try {
                const r = (await api.post(`/imports/${kind}`, formData(file, kind === "osv" ? { period } : undefined))).data;
                setResult(r); reload();
              } catch (e) { showErr(e); }
            }} />
            {result && (
              <Alert style={{ marginTop: 12 }} type={result.errors?.length ? "warning" : "success"} showIcon
                message={"Результат: " + Object.entries(result.stats || {}).map(([k, v]) => `${{ lines_added: "дополнено строками", created: "создано", existing: "уже было", updated: "обновлено", skipped: "пропущено" }[k] || k}: ${v}`).join(", ")}
                description={result.errors?.length ? <ul style={{ margin: 0 }}>{result.errors.slice(0, 30).map((e: any, i: number) => <li key={i}>Строка {e.row}: {e.error}</li>)}</ul> : undefined} />
            )}
          </Card>
        </Col>
      </Row>
      <Card size="small" title="История импорта" style={{ marginTop: 16 }}>
        <Table<any> size="small" rowKey="id" dataSource={data?.batches || []}
          columns={[{ title: "Дата", dataIndex: "created_at", render: fmtDateTime }, { title: "Источник", dataIndex: "source", render: (s) => <Tag>{s}</Tag> },
            { title: "Кто", dataIndex: "user" }, { title: "Итог", dataIndex: "stats", render: (s) => JSON.stringify(s) },
            { title: "Ошибок", dataIndex: "errors", render: (e) => e?.length || 0 }]} />
      </Card>
    </>
  );
}
