import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "./api";

export type Org = { id: number; name: string; inn: string; role: string; role_title: string };
export type Me = { id: number; email: string; full_name: string; is_superadmin: boolean; organizations: Org[] };
export type Meta = Record<string, Record<string, string>>;

type Ctx = {
  me: Me | null;
  org: Org | null;
  meta: Meta;
  setOrg: (id: number) => void;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  reload: () => Promise<void>;
  can: (perm: "write" | "decide_critical" | "archive" | "manage") => boolean;
  loading: boolean;
};

const AuthCtx = createContext<Ctx>(null as any);
export const useAuth = () => useContext(AuthCtx);

const PERMS: Record<string, string[]> = {
  write: ["chief_accountant", "accountant"],
  decide_critical: ["chief_accountant"],
  archive: ["chief_accountant"],
  manage: ["chief_accountant"],
};

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [meta, setMeta] = useState<Meta>({});
  const [orgId, setOrgId] = useState<number | null>(Number(localStorage.getItem("iacs_org")) || null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    if (!localStorage.getItem("iacs_token")) {
      setLoading(false);
      return;
    }
    try {
      const [m, mt] = await Promise.all([api.get("/auth/me"), api.get("/meta")]);
      setMe(m.data);
      setMeta(mt.data);
      const orgs: Org[] = m.data.organizations;
      if (!orgs.find((o) => o.id === orgId) && orgs.length) {
        localStorage.setItem("iacs_org", String(orgs[0].id));
        setOrgId(orgs[0].id);
      }
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const login = async (email: string, password: string) => {
    const r = await api.post("/auth/login", { email, password });
    localStorage.setItem("iacs_token", r.data.access_token);
    await reload();
  };
  const logout = () => {
    localStorage.removeItem("iacs_token");
    setMe(null);
    window.location.href = "/login";
  };
  const setOrg = (id: number) => {
    localStorage.setItem("iacs_org", String(id));
    setOrgId(id);
    window.location.reload(); // полная перезагрузка — данные другой организации не смешиваются в кеше страниц
  };
  const org = me?.organizations.find((o) => o.id === orgId) || null;
  const can = (perm: keyof typeof PERMS) => !!org && (org.role === "admin" || PERMS[perm].includes(org.role));

  return (
    <AuthCtx.Provider value={{ me, org, meta, setOrg, login, logout, reload, can, loading }}>{children}</AuthCtx.Provider>
  );
}
