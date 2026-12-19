const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
const csrfCookieName = import.meta.env.VITE_CSRF_COOKIE_NAME?.trim() || "example_csrf";
const csrfHeaderName = import.meta.env.VITE_CSRF_HEADER_NAME?.trim() || "x-csrf-token";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(`${status} ${message}`);
    this.name = "ApiError";
  }
}

export function retryAfterSeconds(value: string | null): number | null {
  if (!value) return null;
  const seconds = Number(value);
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
}

export function apiUrl(path: string): string {
  return `${apiBaseUrl}${path}`;
}

export function csrfHeaders(): Record<string, string> {
  const cookiePrefix = `${csrfCookieName}=`;
  const token = document.cookie
    .split("; ")
    .find((item) => item.startsWith(cookiePrefix))
    ?.slice(cookiePrefix.length);
  return token ? { [csrfHeaderName]: decodeURIComponent(token) } : {};
}

export async function checkResponse(response: Response): Promise<Response> {
  if (response.ok) return response;
  let detail = response.statusText;
  try {
    const payload = await response.json();
    if (typeof payload?.detail === "string") detail = payload.detail;
  } catch {
    // An upstream proxy may respond with a non-JSON error.
  }
  throw new ApiError(response.status, detail, retryAfterSeconds(response.headers.get("retry-after")));
}

export async function request<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(apiUrl(path), {
    headers: { accept: "application/json" },
    credentials: "include",
    signal,
  });
  await checkResponse(response);
  return response.json();
}

type MutationMethod = "POST" | "PATCH" | "DELETE";

async function send(
  path: string,
  method: MutationMethod,
  body: unknown,
  signal?: AbortSignal,
  accept = "application/json",
) {
  const headers: Record<string, string> = { accept, ...csrfHeaders() };
  const isForm = body instanceof FormData || body instanceof URLSearchParams;
  if (body !== undefined && !isForm) headers["content-type"] = "application/json";
  const response = await fetch(apiUrl(path), {
    method, headers, credentials: "include", signal,
    body: isForm ? body : JSON.stringify(body),
  });
  return checkResponse(response);
}

export async function requestMutation<T>(
  path: string,
  method: MutationMethod,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await send(path, method, body, signal);
  return response.json();
}

export async function requestEmpty(path: string, method: MutationMethod, signal?: AbortSignal): Promise<void> {
  await send(path, method, undefined, signal);
}

export function requestJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return requestMutation<T>(path, "POST", body, signal);
}

export async function requestCsv(path: string, body: unknown, signal?: AbortSignal): Promise<Blob> {
  const response = await send(path, "POST", body, signal, "text/csv");
  return response.blob();
}
