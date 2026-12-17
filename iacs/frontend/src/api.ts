import axios, { AxiosError } from "axios";
import { message } from "antd";

export const api = axios.create({ baseURL: "/api" });

api.interceptors.request.use((cfg) => {
  const token = localStorage.getItem("iacs_token");
  const org = localStorage.getItem("iacs_org");
  if (token) cfg.headers.Authorization = `Bearer ${token}`;
  if (org) cfg.headers["X-Org-Id"] = org;
  return cfg;
});

api.interceptors.response.use(
  (r) => r,
  async (err: AxiosError<any>) => {
    if (err.response?.status === 401 && !err.config?.url?.includes("/auth/login")) {
      localStorage.removeItem("iacs_token");
      window.location.href = "/login";
    }
    return Promise.reject(err);
  },
);

/** Текст ошибки сервера для пользователя. */
export function errText(e: unknown): string {
  const ax = e as AxiosError<any>;
  let d = ax?.response?.data?.detail;
  if (d instanceof Blob) return "Ошибка сервера";
  if (Array.isArray(d)) d = d.map((x: any) => `${(x.loc || []).slice(1).join(".")}: ${x.msg}`).join("; ");
  return d || ax?.message || String(e);
}

export function showErr(e: unknown) {
  message.error(errText(e), 6);
}

/** Скачивание файла (PDF/XLSX) с авторизацией. */
export async function download(url: string, params?: Record<string, any>, fallbackName = "file") {
  try {
    const r = await api.get(url, { params, responseType: "blob" });
    const cd = (r.headers["content-disposition"] as string) || "";
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
    const name = m ? decodeURIComponent(m[1]) : fallbackName;
    const href = URL.createObjectURL(r.data);
    const a = document.createElement("a");
    a.href = href;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 5000);
  } catch (e) {
    showErr(e);
  }
}

export async function openFile(fileId: number) {
  try {
    const r = await api.get(`/files/${fileId}`, { responseType: "blob" });
    window.open(URL.createObjectURL(r.data), "_blank");
  } catch (e) {
    showErr(e);
  }
}
