import axios from "axios";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
export const API = `${BACKEND_URL}/api`;

export const TOKEN_KEY = "nobet-token";
export const STATION_KEY = "nobet-istasyon";

function getAuthStorage() {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

const AUTH_STORAGE = getAuthStorage();

export function readAuthValue(key) {
  return AUTH_STORAGE?.getItem(key) || "";
}

export function writeAuthValue(key, value) {
  if (!AUTH_STORAGE) return;
  AUTH_STORAGE.setItem(key, value);
}

export function removeAuthValue(key) {
  AUTH_STORAGE?.removeItem(key);
}

// Eski sürümlerde token/istasyon bilgisi kalıcı olarak localStorage'da tutuluyordu.
// Bu yardımcı yalnızca o eski kalıcı kayıtları temizler; aktif oturumu (sessionStorage) TUTAR.
export function clearLegacyAuthStorage() {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(STATION_KEY);
  } catch {
    // no-op
  }
}

// Aktif oturumu tamamen kapatır (çıkış / 401). Hem sessionStorage hem de
// eski localStorage kayıtlarını temizler.
export function clearAuthStorage() {
  removeAuthValue(TOKEN_KEY);
  removeAuthValue(STATION_KEY);
  clearLegacyAuthStorage();
}

export const api = axios.create({ baseURL: API });

api.interceptors.request.use((config) => {
  const token = readAuthValue(TOKEN_KEY);
  if (token) config.headers.Authorization = `Bearer ${token}`;
  const st = readAuthValue(STATION_KEY);
  if (st) config.headers["X-Istasyon-Id"] = st;
  return config;
});

api.interceptors.response.use(
  (r) => r,
  (err) => {
    const url = err.config?.url || "";
    if (err.response?.status === 401 && !url.includes("/auth/login")) {
      clearAuthStorage();
      if (window.location.pathname !== "/login") window.location.href = "/login";
    }
    return Promise.reject(err);
  }
);

export function formatApiError(e) {  const detail = e.response?.data?.detail;
  if (detail == null) return e.message || "Bir hata oluştu";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail.map((x) => (x && typeof x.msg === "string" ? x.msg : JSON.stringify(x))).join(" ");
  if (detail && typeof detail.msg === "string") return detail.msg;
  return String(detail);
}

export async function downloadFile(path, filename) {
  const res = await api.get(path, { responseType: "blob" });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export const PERSONNEL_LABELS = {
  paramedik: "Paramedik",
  att: "ATT",
  surucu: "Sürücü",
  saglikci: "Eski sağlıkçı türü (düzenle)",
  saglikci_surucu: "Eski karma tür (düzenle)",
};

export const TASK_LABELS = {
  saglikci_24: "24s Sağlık Nöbeti (09:00-09:00)",
  surucu_gunduz: "Gündüz Sürücü (09:00-21:00)",
  surucu_gece: "Gece Sürücü (21:00-09:00)",
  surucu_24: "24s Sürücü (09:00-09:00)",
};

export const PRESET_PERSONNEL_COLORS = [
  "#2563EB", "#0891B2", "#0D9488", "#16A34A", "#65A30D",
  "#CA8A04", "#EA580C", "#DC2626", "#E11D48", "#9333EA",
  "#4F46E5", "#334155", "#BFDBFE", "#BAE6FD", "#A7F3D0",
  "#FDE68A", "#FED7AA", "#FECACA", "#E9D5FF", "#E2E8F0",
];

export function getContrastTextColor(hexColor) {
  if (typeof hexColor !== "string") return "#111827";
  const clean = hexColor.trim();
  if (!/^#[0-9a-fA-F]{6}$/.test(clean)) return "#111827";
  const r = parseInt(clean.slice(1, 3), 16);
  const g = parseInt(clean.slice(3, 5), 16);
  const b = parseInt(clean.slice(5, 7), 16);
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance > 0.58 ? "#111827" : "#FFFFFF";
}

export function getYearOptions(centerYear = new Date().getFullYear()) {
  const start = Math.min(2024, centerYear - 2);
  const end = Math.max(centerYear + 5, 2030);
  const years = [];
  for (let y = start; y <= end; y += 1) years.push(y);
  return years;
}

export const MONTHS_TR = [
  "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
  "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
];

export const DAYS_TR = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cts", "Paz"];

export function trDayShort(dateStr) {
  const d = new Date(dateStr + "T00:00:00");
  return DAYS_TR[(d.getDay() + 6) % 7];
}
