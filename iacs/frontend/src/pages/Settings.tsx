import { useState } from "react";
import { Alert, Button, Card, Checkbox, Col, Form, Input, Modal, Popconfirm, Row, Select, Space, Table, Tabs, Tag, message } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import { api, showErr } from "../api";
import { PageTitle, useLoad } from "../components/common";
import { AuditTimeline } from "./Counterparties";
import { fmtDateTime } from "../utils";
import { useAuth } from "../auth";

function Organizations() {
  const { me, reload: reloadMe } = useAuth();
  const { data, reload } = useLoad<any[]>("/organizations");
  const [edit, setEdit] = useState<any>(null);
  const [form] = Form.useForm();
  return (
    <>
      {me?.is_superadmin && <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => { form.resetFields(); setEdit({}); }}>Добавить организацию</Button>}
      <Table<any> size="small" rowKey="id" dataSource={data || []}
        columns={[{ title: "Наименование", dataIndex: "name" }, { title: "ИНН", dataIndex: "inn" },
          { title: "Режим", dataIndex: "tax_regime", render: (r) => ({ general: "общий", simplified_vat: "упрощённый НДС", turnover: "налог с оборота" } as any)[r] },
          { title: "НДС", dataIndex: "vat_payer", render: (v) => (v ? "плательщик" : "нет") },
          { title: "", render: (_, o) => <a onClick={() => { form.setFieldsValue(o); setEdit(o); }}>изменить</a> }]} />
      <Modal title="Организация (юридическое лицо)" open={!!edit} width={720} destroyOnHidden onCancel={() => setEdit(null)} onOk={() => form.submit()}>
        <Form form={form} layout="vertical" initialValues={{ vat_payer: true, tax_regime: "general" }} onFinish={async (v) => {
          try { edit?.id ? await api.put(`/organizations/${edit.id}`, v) : await api.post("/organizations", v); message.success("Сохранено"); setEdit(null); reload(); reloadMe(); } catch (e) { showErr(e); }
        }}>
          <Row gutter={12}>
            <Col span={16}><Form.Item name="name" label="Наименование" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={8}><Form.Item name="inn" label="ИНН" rules={[{ required: true }]}><Input disabled={!!edit?.id} /></Form.Item></Col>
            <Col span={12}><Form.Item name="tax_regime" label="Режим налогообложения"><Select options={[{ value: "general", label: "Общий" }, { value: "simplified_vat", label: "Упрощённый НДС" }, { value: "turnover", label: "Налог с оборота" }]} /></Form.Item></Col>
            <Col span={12}><Form.Item name="vat_payer" valuePropName="checked" label=" "><Checkbox>Плательщик НДС</Checkbox></Form.Item></Col>
            <Col span={24}><Form.Item name="address" label="Адрес"><Input /></Form.Item></Col>
            <Col span={10}><Form.Item name="bank_account" label="Р/с"><Input /></Form.Item></Col>
            <Col span={4}><Form.Item name="bank_mfo" label="МФО"><Input /></Form.Item></Col>
            <Col span={10}><Form.Item name="bank_name" label="Банк"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="director" label="Руководитель"><Input /></Form.Item></Col>
            <Col span={12}><Form.Item name="chief_accountant" label="Главный бухгалтер"><Input /></Form.Item></Col>
          </Row>
        </Form>
      </Modal>
    </>
  );
}

function Users() {
  const { data, reload } = useLoad<any[]>("/users");
  const [edit, setEdit] = useState<any>(null);
  const [form] = Form.useForm();
  return (
    <>
      <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => { form.resetFields(); setEdit({}); }}>Добавить пользователя</Button>
      <Table<any> size="small" rowKey="id" dataSource={data || []}
        columns={[{ title: "ФИО", dataIndex: "full_name" }, { title: "Email", dataIndex: "email" },
          { title: "Роли", dataIndex: "memberships", render: (m: any[]) => m?.map((x) => <Tag key={x.organization_id}>{x.organization_name}: {x.role_title}</Tag>) },
          { title: "Админ", dataIndex: "is_superadmin", render: (v) => (v ? <Tag color="red">да</Tag> : "") },
          { title: "Активен", dataIndex: "is_active", render: (v) => (v ? "да" : <Tag>отключён</Tag>) },
          { title: "", render: (_, u) => <a onClick={() => { form.setFieldsValue({ ...u, password: "" }); setEdit(u); }}>изменить</a> }]} />
      <Modal title="Пользователь" open={!!edit} destroyOnHidden onCancel={() => setEdit(null)} onOk={() => form.submit()}>
        <Form form={form} layout="vertical" initialValues={{ is_active: true }} onFinish={async (v) => {
          const body = { ...v }; if (!body.password) delete body.password;
          try { edit?.id ? await api.put(`/users/${edit.id}`, body) : await api.post("/users", body); message.success("Сохранено"); setEdit(null); reload(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="full_name" label="ФИО" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="email" label="Email" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="password" label={edit?.id ? "Новый пароль (пусто — без изменений)" : "Пароль (не менее 8 символов)"} rules={edit?.id ? [] : [{ required: true, min: 8 }]}><Input.Password /></Form.Item>
          <Form.Item name="is_active" valuePropName="checked"><Checkbox>Активен</Checkbox></Form.Item>
          <Form.Item name="is_superadmin" valuePropName="checked"><Checkbox>Администратор системы (доступ ко всем организациям)</Checkbox></Form.Item>
        </Form>
      </Modal>
    </>
  );
}

function Members() {
  const { me, meta, org } = useAuth();
  const { data, reload } = useLoad<any[]>("/members");
  const users = useLoad<any[]>(me?.is_superadmin ? "/users" : null);
  const [form] = Form.useForm();
  return (
    <>
      <Alert style={{ marginBottom: 12 }} type="info" message={`Доступ к организации «${org?.name}». Данные разных организаций не смешиваются: пользователь видит только те юрлица, к которым ему выдан доступ.`} />
      {me?.is_superadmin && (
        <Form form={form} layout="inline" style={{ marginBottom: 12 }} onFinish={async (v) => {
          try { await api.post("/members", v); message.success("Доступ выдан"); form.resetFields(); reload(); } catch (e) { showErr(e); }
        }}>
          <Form.Item name="user_id" rules={[{ required: true }]}><Select style={{ width: 300 }} placeholder="Пользователь" showSearch optionFilterProp="label"
            options={(users.data || []).map((u) => ({ value: u.id, label: `${u.full_name} (${u.email})` }))} /></Form.Item>
          <Form.Item name="role" rules={[{ required: true }]}><Select style={{ width: 280 }} placeholder="Роль" options={Object.entries(meta.roles || {}).map(([value, label]) => ({ value, label }))} /></Form.Item>
          <Button type="primary" htmlType="submit">Выдать доступ</Button>
        </Form>
      )}
      <Table<any> size="small" rowKey="id" dataSource={data || []}
        columns={[{ title: "Пользователь", dataIndex: "full_name" }, { title: "Email", dataIndex: "email" }, { title: "Роль", dataIndex: "role", render: (r) => meta.roles?.[r] || r },
          { title: "", render: (_, m) => <Popconfirm title="Отозвать доступ?" onConfirm={async () => { try { await api.delete(`/members/${m.id}`); reload(); } catch (e) { showErr(e); } }}><a>отозвать</a></Popconfirm> }]} />
    </>
  );
}

function Credentials() {
  const { me } = useAuth();
  const { data, reload } = useLoad<any[]>("/credentials");
  const [form] = Form.useForm();
  return (
    <>
      <Alert style={{ marginBottom: 12 }} type="info" showIcon message="Ключи API хранятся в зашифрованном виде и не показываются после сохранения."
        description="Ключ Anthropic включает AI-функции: извлечение данных из документов, анализ предмета и противоречий. Без ключа все проверки по правилам работают полностью." />
      <Form form={form} layout="inline" style={{ marginBottom: 12 }} onFinish={async (v) => {
        try { await api.post("/credentials", v); message.success("Ключ сохранён"); form.resetFields(); reload(); } catch (e) { showErr(e); }
      }}>
        <Form.Item name="provider" initialValue="anthropic"><Select style={{ width: 160 }} options={[{ value: "anthropic", label: "Anthropic (AI)" }, { value: "didox", label: "Didox" }]} /></Form.Item>
        <Form.Item name="secret" rules={[{ required: true }]}><Input.Password style={{ width: 360 }} placeholder="Ключ API" /></Form.Item>
        <Form.Item name="label"><Input placeholder="Описание" /></Form.Item>
        {me?.is_superadmin && <Form.Item name="global_scope" valuePropName="checked"><Checkbox>для всех организаций</Checkbox></Form.Item>}
        <Button type="primary" htmlType="submit">Сохранить</Button>
      </Form>
      <Table<any> size="small" rowKey="id" dataSource={data || []}
        columns={[{ title: "Сервис", dataIndex: "provider" }, { title: "Ключ", dataIndex: "masked" }, { title: "Описание", dataIndex: "label" },
          { title: "Область", dataIndex: "organization_id", render: (v) => (v ? "эта организация" : "все организации") },
          { title: "Активен", dataIndex: "is_active", render: (v) => (v ? "да" : "нет") }, { title: "Добавлен", dataIndex: "created_at", render: fmtDateTime },
          { title: "", render: (_, c) => c.is_active && <Popconfirm title="Отключить ключ?" onConfirm={async () => { try { await api.delete(`/credentials/${c.id}`); reload(); } catch (e) { showErr(e); } }}><a>отключить</a></Popconfirm> }]} />
    </>
  );
}

function Audit() {
  const [f, setF] = useState<any>({});
  const { data } = useLoad<any[]>("/audit", { ...f, limit: 500 });
  return (
    <>
      <Space style={{ marginBottom: 12 }}>
        <Select allowClear placeholder="Объект" style={{ width: 200 }} onChange={(v) => setF({ ...f, entity_type: v })}
          options={["invoice", "contract", "supplement", "counterparty", "payment", "primary_document", "file", "membership", "user", "legal_norm"].map((v) => ({ value: v }))} />
        <Select allowClear placeholder="Действие" style={{ width: 200 }} onChange={(v) => setF({ ...f, action: v })}
          options={["create", "update", "archive", "restore", "upload", "verify", "decide", "import", "login", "login_failed", "allocate"].map((v) => ({ value: v }))} />
      </Space>
      <AuditTimeline items={data || []} />
    </>
  );
}

export default function Settings() {
  const { me, org, can } = useAuth();
  const items = [
    { key: "org", label: "Организации", children: <Organizations /> },
    ...(me?.is_superadmin ? [{ key: "users", label: "Пользователи", children: <Users /> }] : []),
    ...(org && can("manage") ? [{ key: "members", label: "Доступ к организации", children: <Members /> }, { key: "keys", label: "Ключи API", children: <Credentials /> }] : []),
    ...(org ? [{ key: "audit", label: "Журнал действий", children: <Audit /> }] : []),
  ];
  return (
    <>
      <PageTitle title="Пользователи и настройки" />
      <Card><Tabs items={items} /></Card>
    </>
  );
}
