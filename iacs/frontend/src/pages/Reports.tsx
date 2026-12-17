import { useState } from "react";
import { Button, Card, Col, List, Row, Space, Table, Typography } from "antd";
import { FileExcelOutlined, FilePdfOutlined } from "@ant-design/icons";
import { useSearchParams } from "react-router-dom";
import { download } from "../api";
import { PageTitle, useLoad } from "../components/common";
import { fmtDate, fmtMoney, StatusTag } from "../utils";

export default function Reports() {
  const [sp] = useSearchParams();
  const { data: list } = useLoad<any[]>("/reports");
  const [key, setKey] = useState<string>(sp.get("r") || "active_contracts");
  const { data, loading } = useLoad<any>(`/reports/${key}`);
  const render = (t: string) => (v: any) => t === "money" ? fmtMoney(v) : t === "date" ? fmtDate(v) : t === "status" ? <StatusTag status={v} /> : v;
  return (
    <>
      <PageTitle title="Отчёты" extra={<Space>
        <Button icon={<FileExcelOutlined />} onClick={() => download(`/reports/${key}`, { format: "xlsx" }, `${key}.xlsx`)}>Excel</Button>
        <Button icon={<FilePdfOutlined />} onClick={() => download(`/reports/${key}`, { format: "pdf" }, `${key}.pdf`)}>PDF</Button>
      </Space>} />
      <Row gutter={16}>
        <Col span={6}>
          <Card size="small"><List dataSource={list || []} renderItem={(r: any) => (
            <List.Item className="clickable" onClick={() => setKey(r.key)} style={{ fontWeight: r.key === key ? 700 : 400 }}>{r.title}</List.Item>)} /></Card>
        </Col>
        <Col span={18}>
          <Card size="small" title={data?.title}>
            <Table<any> size="small" loading={loading} rowKey={(_, i) => String(i)} dataSource={data?.rows || []} pagination={{ pageSize: 50 }}
              columns={(data?.columns || []).map((c: any) => ({ title: c.title, dataIndex: c.key, align: c.type === "money" ? "right" : "left", render: render(c.type) }))} />
            <Typography.Text type="secondary">Строк: {data?.rows?.length ?? 0}</Typography.Text>
          </Card>
        </Col>
      </Row>
    </>
  );
}
