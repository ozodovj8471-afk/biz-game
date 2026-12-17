import { useState } from "react";
import { Button, Card, Form, Input, Typography, Alert } from "antd";
import { AuditOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { errText } from "../api";

export default function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", background: "#1f4e79" }}>
      <Card style={{ width: 400 }}>
        <Typography.Title level={3} style={{ textAlign: "center" }}><AuditOutlined /> IACS</Typography.Title>
        <Typography.Paragraph type="secondary" style={{ textAlign: "center" }}>
          Интеллектуальная система контроля бухгалтерских документов
        </Typography.Paragraph>
        {err && <Alert type="error" message={err} style={{ marginBottom: 16 }} />}
        <Form layout="vertical" onFinish={async (v) => {
          setBusy(true); setErr(null);
          try { await login(v.email, v.password); nav("/"); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
        }}>
          <Form.Item name="email" label="Email" rules={[{ required: true }]}><Input autoFocus /></Form.Item>
          <Form.Item name="password" label="Пароль" rules={[{ required: true }]}><Input.Password /></Form.Item>
          <Button type="primary" htmlType="submit" block loading={busy}>Войти</Button>
        </Form>
      </Card>
    </div>
  );
}
