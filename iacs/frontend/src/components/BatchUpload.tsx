import { useState } from "react";
import { Alert, Button, Modal, Select, Space, Table, Tag, Upload, message } from "antd";
import { CloudUploadOutlined, InboxOutlined } from "@ant-design/icons";
import { Link } from "react-router-dom";
import { api, showErr } from "../api";

const STATUS: Record<string, [string, string]> = {
  created: ["green", "создан"], existing: ["blue", "уже есть"], skipped: ["gold", "пропущен"], error: ["red", "ошибка"],
};
const KINDS = [
  { value: "", label: "Определить по заголовку" }, { value: "contract", label: "Все — договоры" },
  { value: "act_services", label: "Все — акты оказанных услуг" }, { value: "act_works", label: "Все — акты выполненных работ" },
  { value: "waybill", label: "Все — накладные" }, { value: "acceptance_act", label: "Все — акты приёма-передачи" },
];

/** Пакетная загрузка договоров и актов/накладных: тип и контрагент определяются по тексту каждого файла. */
export default function BatchUpload({ onDone }: { onDone?: () => void }) {
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [kind, setKind] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const close = () => { setOpen(false); setFiles([]); setResult(null); };
  const send = async () => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (kind) fd.append("kind", kind);
    setBusy(true);
    try {
      const r = (await api.post("/files/batch", fd, { timeout: 30 * 60 * 1000 })).data;
      setResult(r);
      message.success(`Создано: ${r.stats.created || 0}`);
      onDone?.();
    } catch (e) { showErr(e); } finally { setBusy(false); }
  };
  return (
    <>
      <Button icon={<CloudUploadOutlined />} onClick={() => setOpen(true)}>Пакетная загрузка</Button>
      <Modal open={open} onCancel={close} width={1000} title="Пакетная загрузка договоров, актов и накладных" destroyOnClose
        footer={result ? <Button onClick={close}>Закрыть</Button> : <Space>
          <Button onClick={close}>Отмена</Button>
          <Button type="primary" loading={busy} disabled={!files.length} onClick={send}>Загрузить {files.length || ""}</Button>
        </Space>}>
        {!result && <>
          <Alert type="info" showIcon style={{ marginBottom: 12 }} message="Каждый файл разбирается отдельно: тип документа — по заголовку, контрагент — по ИНН в тексте."
            description="Договоры создаются в статусе «Проект» — проверьте поля и подтвердите каждый. Акты и накладные привязываются к договору по номеру из текста. Доп. соглашения пакетно не применяются — загрузите их в разделе «Доп. соглашения»." />
          <Space style={{ marginBottom: 12 }}>Тип документов: <Select style={{ width: 300 }} value={kind} onChange={setKind} options={KINDS} /></Space>
          <Upload.Dragger multiple accept=".pdf,.docx,.jpg,.jpeg,.png,.tif,.tiff" fileList={files.map((f, i) => ({ uid: String(i), name: f.name, status: "done" as const }))}
            beforeUpload={(f, list) => { if (f === list[0]) setFiles((prev) => [...prev, ...list]); return false; }}
            onRemove={(f) => { setFiles((prev) => prev.filter((_, i) => String(i) !== f.uid)); }}>
            <p className="ant-upload-drag-icon"><InboxOutlined /></p>
            <p className="ant-upload-text">Перетащите файлы (PDF, Word, сканы) или нажмите для выбора</p>
            <p className="ant-upload-hint">До 100 файлов за раз. Сканы распознаются OCR — это может занять несколько минут.</p>
          </Upload.Dragger>
        </>}
        {result && <>
          <Space style={{ marginBottom: 12 }}>{Object.entries(STATUS).map(([k, [c, t]]) => result.stats[k] ? <Tag key={k} color={c}>{t}: {result.stats[k]}</Tag> : null)}</Space>
          <Table<any> size="small" rowKey={(_, i) => String(i)} dataSource={result.results} pagination={false} scroll={{ y: 480 }}
            columns={[
              { title: "Файл", dataIndex: "file", width: 220 },
              { title: "Результат", dataIndex: "status", width: 110, render: (s) => <Tag color={STATUS[s]?.[0]}>{STATUS[s]?.[1] || s}</Tag> },
              { title: "Тип", dataIndex: "doc_type", width: 130 },
              { title: "Что сделано", render: (_, r) => <>
                {r.object?.type === "contract" ? <Link to={`/contracts/${r.object.id}`} onClick={close}>{r.message}</Link> : r.message}
                {(r.warnings || []).map((w: string, i: number) => <div key={i} style={{ color: "#ad6800", fontSize: 12 }}>{w}</div>)}
              </> },
            ]} />
        </>}
      </Modal>
    </>
  );
}
