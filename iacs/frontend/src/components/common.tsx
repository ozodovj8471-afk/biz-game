import { useEffect, useState, useCallback } from "react";
import { Button, Descriptions, Input, Modal, Popconfirm, Space, Table, Tag, Typography, Upload, message } from "antd";
import { InboxOutlined, RollbackOutlined, InboxOutlined as ArchiveIcon } from "@ant-design/icons";
import { api, showErr } from "../api";
import { NormStatus, SeverityTag } from "../utils";

export function PageTitle({ title, extra }: { title: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <div className="page-title">
      <h2>{title}</h2>
      <Space wrap>{extra}</Space>
    </div>
  );
}

/** Загрузка данных с повторным запросом. */
export function useLoad<T>(url: string | null, params?: Record<string, any>, deps: any[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(false);
  const key = JSON.stringify(params || {});
  const load = useCallback(async () => {
    if (!url) return;
    setLoading(true);
    try {
      const r = await api.get(url, { params });
      setData(r.data);
    } catch (e) {
      showErr(e);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, key, ...deps]);
  useEffect(() => {
    load();
  }, [load]);
  return { data, loading, reload: load, setData };
}

/** Архивирование с обязательной причиной (физического удаления в системе нет). */
export function ArchiveButton({ url, archived, onDone, restoreUrl }: { url: string; archived?: boolean; onDone: () => void; restoreUrl?: string }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  if (archived)
    return (
      <Popconfirm title="Восстановить из архива?" onConfirm={async () => {
        try { await api.post(restoreUrl || url.replace(/archive$/, "restore")); message.success("Восстановлено"); onDone(); } catch (e) { showErr(e); }
      }}>
        <Button icon={<RollbackOutlined />}>Восстановить</Button>
      </Popconfirm>
    );
  return (
    <>
      <Button icon={<ArchiveIcon />} onClick={() => setOpen(true)}>В архив</Button>
      <Modal
        title="Перенос в архив"
        open={open}
        okText="В архив"
        onCancel={() => setOpen(false)}
        onOk={async () => {
          try {
            await api.post(url, { reason });
            message.success("Перенесено в архив (данные сохранены, действие записано в журнал)");
            setOpen(false);
            onDone();
          } catch (e) {
            showErr(e);
          }
        }}
      >
        <Typography.Paragraph type="secondary">Документы не удаляются: запись переносится в архив и может быть восстановлена.</Typography.Paragraph>
        <Input.TextArea rows={3} placeholder="Причина (обязательно)" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
    </>
  );
}

export type Finding = {
  id: number; stage: number; code: string; severity: string; title: string; description: string; document_label?: string;
  document_type?: string; document_id?: number; contract_clause?: string; risk?: string; action?: string;
  legal_refs?: { code: string; text: string; verification_status: string; source_url?: string }[] | null; source: string;
  resolution_status?: string; resolution_comment?: string; resolved_by_name?: string;
  clause?: string; norms?: string[];
};

export const STAGES: Record<number, string> = {
  1: "1. Идентификация", 2: "2. Договор", 3: "3. Финансы", 4: "4. Первичные документы", 5: "5. Оплата", 7: "Налоги", 8: "AI-анализ",
};

export function LegalRefs({ refs }: { refs?: Finding["legal_refs"] }) {
  if (!refs || !refs.length) return null;
  return (
    <div style={{ marginTop: 6 }}>
      {refs.map((r, i) => (
        <div key={i} style={{ fontSize: 12 }}>
          <NormStatus s={r.verification_status} />{" "}
          {r.source_url ? <a href={r.source_url} target="_blank" rel="noreferrer">{r.text}</a> : r.text}
        </div>
      ))}
    </div>
  );
}

export function FindingsTable({ findings, onResolve }: { findings: Finding[]; onResolve?: (f: Finding) => void }) {
  const order: Record<string, number> = { red: 0, orange: 1, yellow: 2, info: 3 };
  const rows = [...findings].sort((a, b) => (order[a.severity] - order[b.severity]) || a.stage - b.stage);
  return (
    <Table
      size="small"
      rowKey="id"
      dataSource={rows}
      pagination={false}
      rowClassName={(r) => (r.severity === "red" ? "row-red" : r.severity === "orange" ? "row-orange" : "")}
      columns={[
        { title: "Уровень", dataIndex: "severity", width: 130, render: (s) => <SeverityTag s={s} /> },
        { title: "Этап", dataIndex: "stage", width: 140, render: (s, r) => <>{STAGES[s] || s}{r.source === "ai" && <Tag color="purple">AI</Tag>}</> },
        {
          title: "Что выявлено",
          render: (_, f) => (
            <div>
              <b>{f.title}</b>
              <div style={{ whiteSpace: "pre-wrap" }}>{f.description}</div>
              {f.risk && <div><Typography.Text type="danger">Риск: </Typography.Text>{f.risk}</div>}
              {f.action && <div><Typography.Text strong>Действие: </Typography.Text>{f.action}</div>}
              <LegalRefs refs={f.legal_refs} />
            </div>
          ),
        },
        { title: "Документ / пункт договора", width: 220, render: (_, f) => <>{f.document_label}{f.contract_clause && <div><Tag>{f.contract_clause}</Tag></div>}</> },
        ...(onResolve
          ? [{
              title: "Статус", width: 150,
              render: (_: any, f: Finding) =>
                f.severity === "info" ? null : (
                  <Space direction="vertical" size={2}>
                    <Tag color={f.resolution_status === "open" ? "default" : f.resolution_status === "resolved" ? "green" : "blue"}>
                      {{ open: "открыто", resolved: "устранено", accepted: "риск принят" }[f.resolution_status || "open"]}
                    </Tag>
                    {f.resolved_by_name && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{f.resolved_by_name}</Typography.Text>}
                    <Button size="small" onClick={() => onResolve(f)}>Отметить</Button>
                  </Space>
                ),
            }]
          : []),
      ]}
    />
  );
}

/** Перетаскивание файла с отправкой multipart. */
export function DropUpload({ onFile, accept, hint, disabled }: { onFile: (f: File) => Promise<void> | void; accept?: string; hint?: string; disabled?: boolean }) {
  const [busy, setBusy] = useState(false);
  return (
    <Upload.Dragger
      accept={accept}
      disabled={disabled || busy}
      showUploadList={false}
      customRequest={async ({ file }) => {
        setBusy(true);
        try {
          await onFile(file as File);
        } finally {
          setBusy(false);
        }
      }}
    >
      <p className="ant-upload-drag-icon"><InboxOutlined /></p>
      <p className="ant-upload-text">{busy ? "Обработка…" : "Перетащите файл сюда или нажмите для выбора"}</p>
      {hint && <p className="ant-upload-hint">{hint}</p>}
    </Upload.Dragger>
  );
}

export function KV({ items, column = 2 }: { items: [React.ReactNode, React.ReactNode][]; column?: number }) {
  return (
    <Descriptions size="small" bordered column={column} items={items.map(([l, v], i) => ({ key: i, label: l, children: v ?? "—" }))} />
  );
}

export const formData = (file: File, extra?: Record<string, any>) => {
  const fd = new FormData();
  fd.append("file", file);
  Object.entries(extra || {}).forEach(([k, v]) => v !== undefined && v !== null && fd.append(k, String(v)));
  return fd;
};
