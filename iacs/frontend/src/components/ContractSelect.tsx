import { useEffect, useState } from "react";
import { Select } from "antd";
import { api } from "../api";
import { fmtDate } from "../utils";

/** Выбор договора текущей организации. */
export default function ContractSelect({ value, onChange, counterpartyId, allowClear = true, style }: {
  value?: number; onChange?: (v: number) => void; counterpartyId?: number; allowClear?: boolean; style?: React.CSSProperties;
}) {
  const [opts, setOpts] = useState<any[]>([]);
  useEffect(() => {
    api.get("/contracts", { params: { counterparty_id: counterpartyId } }).then((r) => setOpts(r.data)).catch(() => undefined);
  }, [counterpartyId]);
  return (
    <Select showSearch allowClear={allowClear} value={value} onChange={onChange} style={style} placeholder="Выберите договор"
      optionFilterProp="label"
      options={opts.map((c) => ({ value: c.id, label: `№ ${c.number} от ${fmtDate(c.date)} · ${c.counterparty_name || ""}` }))} />
  );
}
