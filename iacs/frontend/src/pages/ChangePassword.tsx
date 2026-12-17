import { Button, Card, Form, Input, message } from "antd";
import { api, showErr } from "../api";
import { PageTitle } from "../components/common";

export default function ChangePassword() {
  const [form] = Form.useForm();
  return (
    <>
      <PageTitle title="Смена пароля" />
      <Card style={{ maxWidth: 420 }}>
        <Form form={form} layout="vertical" onFinish={async (v) => {
          if (v.new_password !== v.repeat) return message.error("Пароли не совпадают");
          try { await api.post("/auth/password", { old_password: v.old_password, new_password: v.new_password }); message.success("Пароль изменён"); form.resetFields(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="old_password" label="Текущий пароль" rules={[{ required: true }]}><Input.Password /></Form.Item>
          <Form.Item name="new_password" label="Новый пароль (не менее 8 символов)" rules={[{ required: true, min: 8 }]}><Input.Password /></Form.Item>
          <Form.Item name="repeat" label="Повторите новый пароль" rules={[{ required: true }]}><Input.Password /></Form.Item>
          <Button type="primary" htmlType="submit">Сохранить</Button>
        </Form>
      </Card>
    </>
  );
}
