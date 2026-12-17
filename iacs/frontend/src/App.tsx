import { useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Button, Dropdown, Input, Layout, Menu, Result, Select, Spin, Typography } from "antd";
import {
  CarryOutOutlined,
  AuditOutlined, BankOutlined, CheckSquareOutlined, DashboardOutlined, FileDoneOutlined, FileProtectOutlined,
  FileSearchOutlined, FileTextOutlined, ImportOutlined, LogoutOutlined, PercentageOutlined, ProfileOutlined,
  SettingOutlined, SnippetsOutlined, TeamOutlined, UserOutlined, BarChartOutlined, KeyOutlined,
} from "@ant-design/icons";
import { useAuth } from "./auth";
import Login from "./pages/Login";
import Dashboard from "./pages/Dashboard";
import { CounterpartyCard, Counterparties } from "./pages/Counterparties";
import { ContractCard, Contracts } from "./pages/Contracts";
import Supplements from "./pages/Supplements";
import Specifications from "./pages/Specifications";
import { InvoiceCard, Invoices } from "./pages/Invoices";
import PrimaryDocs from "./pages/PrimaryDocs";
import Payments from "./pages/Payments";
import Verification from "./pages/Verification";
import Tax from "./pages/Tax";
import MonthClose from "./pages/MonthClose";
import Reports from "./pages/Reports";
import Imports from "./pages/Imports";
import Settings from "./pages/Settings";
import SearchPage from "./pages/Search";
import ChangePassword from "./pages/ChangePassword";

const { Header, Sider, Content } = Layout;

const MENU = [
  { key: "/", icon: <DashboardOutlined />, label: "Главная" },
  { key: "/counterparties", icon: <TeamOutlined />, label: "Контрагенты" },
  { key: "/contracts", icon: <FileProtectOutlined />, label: "Договоры" },
  { key: "/supplements", icon: <SnippetsOutlined />, label: "Доп. соглашения" },
  { key: "/specifications", icon: <ProfileOutlined />, label: "Спецификации" },
  { key: "/invoices", icon: <FileTextOutlined />, label: "Входящие ЭСФ" },
  { key: "/primary", icon: <FileDoneOutlined />, label: "Акты и первичка" },
  { key: "/payments", icon: <BankOutlined />, label: "Платежи" },
  { key: "/verification", icon: <CheckSquareOutlined />, label: "Проверка документов" },
  { key: "/tax", icon: <PercentageOutlined />, label: "Налоговый контроль" },
  { key: "/month-close", icon: <CarryOutOutlined />, label: "Закрытие месяца" },
  { key: "/reports", icon: <BarChartOutlined />, label: "Отчёты" },
  { key: "/imports", icon: <ImportOutlined />, label: "Импорт (Didox, 1С, банк)" },
  { key: "/settings", icon: <SettingOutlined />, label: "Пользователи и настройки" },
];

export default function App() {
  const { me, org, loading, setOrg, logout } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  if (loading) return <Spin fullscreen />;
  if (!me) {
    return (
      <Routes>
        <Route path="*" element={<Login />} />
      </Routes>
    );
  }
  const selected = "/" + (loc.pathname.split("/")[1] || "");

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider collapsible collapsed={collapsed} onCollapse={setCollapsed} width={240} theme="dark">
        <div style={{ color: "#fff", padding: "16px 20px", fontWeight: 700, fontSize: collapsed ? 14 : 18, letterSpacing: 1 }}>
          <AuditOutlined /> {collapsed ? "" : "IACS"}
        </div>
        <Menu theme="dark" mode="inline" selectedKeys={[selected]} items={MENU} onClick={(e) => nav(e.key)} />
      </Sider>
      <Layout>
        <Header style={{ background: "#fff", padding: "0 16px", display: "flex", alignItems: "center", gap: 16, borderBottom: "1px solid #eee" }}>
          <Select
            style={{ minWidth: 320 }}
            value={org?.id}
            placeholder="Выберите организацию"
            onChange={(v) => setOrg(v)}
            options={me.organizations.map((o) => ({ value: o.id, label: `${o.name} · ИНН ${o.inn}` }))}
            notFoundContent="Нет доступных организаций"
          />
          <Input.Search
            placeholder="Поиск: ИНН, наименование, № договора, № ЭСФ, сумма"
            allowClear
            style={{ maxWidth: 480 }}
            onSearch={(q) => q.trim() && nav(`/search?q=${encodeURIComponent(q.trim())}`)}
          />
          <div style={{ flex: 1 }} />
          <Dropdown
            menu={{
              items: [
                { key: "role", label: org ? `Роль: ${org.role_title}` : "Организация не выбрана", disabled: true },
                { key: "pwd", icon: <KeyOutlined />, label: "Сменить пароль", onClick: () => nav("/password") },
                { key: "out", icon: <LogoutOutlined />, label: "Выйти", onClick: logout },
              ],
            }}
          >
            <Button icon={<UserOutlined />}>{me.full_name}</Button>
          </Dropdown>
        </Header>
        <Content style={{ padding: 20 }}>
          {!org && !["/settings", "/password"].includes(selected) ? (
            <Result
              icon={<FileSearchOutlined />}
              title="Нет доступа ни к одной организации"
              subTitle={me.is_superadmin ? "Создайте организацию в разделе «Пользователи и настройки»." : "Обратитесь к администратору."}
              extra={me.is_superadmin && <Button type="primary" onClick={() => nav("/settings")}>Перейти к настройкам</Button>}
            />
          ) : (
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/counterparties" element={<Counterparties />} />
              <Route path="/counterparties/:id" element={<CounterpartyCard />} />
              <Route path="/contracts" element={<Contracts />} />
              <Route path="/contracts/:id" element={<ContractCard />} />
              <Route path="/supplements" element={<Supplements />} />
              <Route path="/specifications" element={<Specifications />} />
              <Route path="/invoices" element={<Invoices />} />
              <Route path="/invoices/:id" element={<InvoiceCard />} />
              <Route path="/primary" element={<PrimaryDocs />} />
              <Route path="/payments" element={<Payments />} />
              <Route path="/verification" element={<Verification />} />
              <Route path="/tax" element={<Tax />} />
              <Route path="/month-close" element={<MonthClose />} />
              <Route path="/reports" element={<Reports />} />
              <Route path="/imports" element={<Imports />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/search" element={<SearchPage />} />
              <Route path="/password" element={<ChangePassword />} />
              <Route path="/login" element={<Navigate to="/" />} />
              <Route path="*" element={<Result status="404" title="Страница не найдена" />} />
            </Routes>
          )}
          <Typography.Text type="secondary" style={{ display: "block", marginTop: 24, fontSize: 12 }}>
            IACS — решения о принятии документов к учёту принимает бухгалтер. Выводы системы основаны на документах, загруженных в базу.
          </Typography.Text>
        </Content>
      </Layout>
    </Layout>
  );
}
