const TOKEN_KEY = "pf_access_token";
const DEV_USER_KEY = "pf_dev_user";
const ADMIN_KEY_STORAGE = "pf_admin_key";
export const API_BASE = ((import.meta as any).env?.VITE_API_BASE_URL || "").replace(/\/$/, "");

export function getAuthHeaders(): Record<string, string> {
  const h: Record<string, string> = {};
  const token = localStorage.getItem(TOKEN_KEY);
  const devUser = localStorage.getItem(DEV_USER_KEY);
  const adminKey = localStorage.getItem(ADMIN_KEY_STORAGE);
  if (token) h["Authorization"] = `Bearer ${token}`;
  if (devUser) h["X-Dev-User"] = devUser;
  if (adminKey) h["X-Admin-Key"] = adminKey;
  return h;
}

export function setAuthSession(token: string | null, devUserId: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
  if (devUserId) localStorage.setItem(DEV_USER_KEY, devUserId);
  else localStorage.removeItem(DEV_USER_KEY);
}

export function hasStoredSession(): boolean {
  return Boolean(localStorage.getItem(TOKEN_KEY) || localStorage.getItem(DEV_USER_KEY));
}

export async function apiFetch<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...getAuthHeaders(),
    ...(init.headers as Record<string, string> | undefined),
  };
  if (init.body && !(init.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const url = path.startsWith("http") ? path : `${API_BASE}${path}`;
  const resp = await fetch(url, { ...init, headers });
  const text = await resp.text();
  let json: any = {};
  try {
    json = text ? JSON.parse(text) : {};
  } catch {
    json = { message: text };
  }
  if (!resp.ok) {
    const msg = json?.error?.message || json?.detail || json?.message || `HTTP ${resp.status}`;
    const err: any = new Error(msg);
    err.code = json?.error?.code;
    err.details = json?.error?.details;
    err.status = resp.status;
    throw err;
  }
  return json as T;
}
