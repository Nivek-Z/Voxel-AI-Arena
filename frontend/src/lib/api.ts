import { reactive } from "vue";

export interface AuthUser {
  id: number;
  username: string;
  display_name: string;
  email: string | null;
  avatar_url: string | null;
  role: "player" | "admin";
  is_admin: boolean;
  scopes: string[];
}

const TOKEN_KEY = "vaa_auth_token";

export const authState = reactive<{
  token: string | null;
  user: AuthUser | null;
  ready: boolean;
}>({
  token: localStorage.getItem(TOKEN_KEY),
  user: null,
  ready: false,
});

export function setAuth(token: string | null, user: AuthUser | null) {
  authState.token = token;
  authState.user = user;
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export async function apiRequest<T = any>(
  path: string,
  options: { method?: string; body?: any; keepalive?: boolean } = {}
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (authState.token) {
    headers["Authorization"] = `Bearer ${authState.token}`;
  }
  const init: RequestInit = {
    method: options.method || "GET",
    headers,
    keepalive: options.keepalive,
  };
  if (options.body instanceof FormData) {
    init.body = options.body;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }

  const res = await fetch(path, init);
  const text = await res.text();
  let data: any = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { error: text };
  }

  if (!res.ok) {
    const msg =
      data.error ||
      (Array.isArray(data.details) ? data.details.join("; ") : null) ||
      Object.values(data || {}).find((value): value is string[] => Array.isArray(value) && typeof value[0] === "string")?.[0] ||
      `HTTP ${res.status}`;
    const err: any = new Error(msg);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data as T;
}

export async function initAuth() {
  if (!authState.token) {
    authState.ready = true;
    return;
  }
  try {
    const data = await apiRequest<{ user: AuthUser }>("/api/v1/auth/me");
    authState.user = data.user;
  } catch {
    setAuth(null, null);
  } finally {
    authState.ready = true;
  }
}
