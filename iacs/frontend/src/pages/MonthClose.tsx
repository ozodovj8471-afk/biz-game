import { useState } from "react";
import { Alert, Card, DatePicker, List, Progress, Space, Tag, Typography } from "antd";
import { CheckCircleTwoTone, ExclamationCircleTwoTone, InfoCircleTwoTone, ClockCircleTwoTone } from "@ant-design/icons";
import dayjs from "dayjs";
import { Link } from "react-router-dom";
import { PageTitle, useLoad } from "../components/common";

const STATE: Record<string, { icon: JSX.Element; tag: [string, string] }> = {
  done: { icon: <CheckCircleTwoTone twoToneColor="#52c41a" />, tag: ["готово", "green"] },
  todo: { icon: <ClockCircleTwoTone twoToneColor="#cf1322" />, tag: ["нужно сделать", "red"] },
  warn: { icon: <ExclamationCircleTwoTone twoToneColor="#d48806" />, tag: ["проверьте", "gold"] },
  info: { icon: <InfoCircleTwoTone />, tag: ["сведения", "blue"] },
};

/** Чек-лист закрытия месяца по данным системы. */
export default function MonthClose() {
  const [month, setMonth] = useState(dayjs().subtract(1, "month"));
  const { data, loading } = useLoad<any>("/month-close", { month: month.format("YYYY-MM") });
  const d = data || { items: [] };
  return (
    <>
      <PageTitle title="Закрытие месяца" extra={<DatePicker picker="month" allowClear={false} value={month} format="MM.YYYY" onChange={(v) => v && setMonth(v)} />} />
      <Card loading={loading}>
        <Space align="center" size="large" style={{ marginBottom: 12 }}>
          <Progress type="circle" size={72} percent={d.total ? Math.round((d.done / d.total) * 100) : 0} format={() => `${d.done ?? 0}/${d.total ?? 0}`} />
          <div>
            <Typography.Title level={5} style={{ margin: 0 }}>{month.format("MMMM YYYY")}: выполнено {d.done ?? 0} из {d.total ?? 0}</Typography.Title>
            <Typography.Text type="secondary">Документы отбираются по дате ЭСФ и платежа. Пункты строятся по данным системы, сами ничего не меняют.</Typography.Text>
          </div>
        </Space>
        <List dataSource={d.items} renderItem={(x: any) => (
          <List.Item extra={x.link && <Link to={x.link}>перейти</Link>}>
            <List.Item.Meta avatar={<span style={{ fontSize: 22 }}>{STATE[x.state].icon}</span>}
              title={<Space>{x.title}<Tag color={STATE[x.state].tag[1]}>{STATE[x.state].tag[0]}</Tag></Space>}
              description={<><div style={{ color: "#333" }}>{x.value}</div>{x.detail && <div>{x.detail}</div>}</>} />
          </List.Item>)} />
        <Alert type="info" showIcon style={{ marginTop: 12 }}
          message="Сроки сдачи отчётности в чек-лист не включены: в законодательной базе системы их нет. Сверяйте с налоговым календарём." />
      </Card>
    </>
  );
}
