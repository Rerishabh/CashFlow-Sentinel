const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/+$/, "") || "http://127.0.0.1:8000";

const TOKEN_STORAGE_KEY = "cashflow_sentinel_access_token";

let unauthorizedHandler: ((message: string) => void) | null = null;

export function setUnauthorizedHandler(handler: ((message: string) => void) | null): void {
  unauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token === null) {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } else {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    }
  } catch {
    // Ignore storage errors in restricted environments
  }
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function requestJson<T>(
  method: "GET" | "POST" | "PATCH",
  path: string,
  options?: {
    params?: Record<string, string | number | boolean | undefined>;
    body?: unknown;
    signal?: AbortSignal;
    skipAuthRedirect?: boolean;
  },
): Promise<T> {
  const url = new URL(`${API_BASE_URL}${path}`);
  if (options?.params) {
    for (const [key, value] of Object.entries(options.params)) {
      if (value !== undefined) {
        url.searchParams.set(key, String(value));
      }
    }
  }

  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options?.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const token = getStoredToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch(url.toString(), {
    method,
    headers,
    body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options?.signal,
  });

  if (!response.ok) {
    let code = `http_${response.status}`;
    let message = `API request failed with HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as {
        error?: { code?: string; message?: string };
      };
      if (errBody.error?.code) {
        code = errBody.error.code;
      }
      if (errBody.error?.message) {
        message = errBody.error.message;
      }
    } catch {
      // Non-JSON error body
    }

    if (response.status === 401 && !options?.skipAuthRedirect && unauthorizedHandler) {
      unauthorizedHandler(message);
    }

    throw new ApiError(response.status, code, message);
  }

  return (await response.json()) as T;
}

export function getJson<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined>,
  signal?: AbortSignal,
): Promise<T> {
  return requestJson<T>("GET", path, { params, signal });
}

export function postJson<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  skipAuthRedirect = false,
): Promise<T> {
  return requestJson<T>("POST", path, { body, signal, skipAuthRedirect });
}

export function patchJson<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return requestJson<T>("PATCH", path, { body, signal });
}
