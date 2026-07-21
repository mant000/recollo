export function getApiBaseUrl(): string {
  return import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";
}

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function formatApiErrorMessage(data: unknown, fallback = "Request failed"): string {
  if (!data) {
    return fallback;
  }
  if (typeof data === "string") {
    return data.trim() || fallback;
  }
  if (typeof data === "number" || typeof data === "boolean") {
    return String(data);
  }
  if (Array.isArray(data)) {
    const messages = data.map((item) => formatValidationItem(item)).filter(Boolean);
    if (messages.length > 0) {
      return messages.join("; ");
    }
    return safeStringify(data, fallback);
  }
  if (typeof data === "object") {
    const record = data as Record<string, unknown>;
    const detail = record.detail;
    if (detail !== undefined) {
      return formatApiErrorMessage(detail, fallback);
    }
    const error = record.error;
    if (error !== undefined) {
      return formatApiErrorMessage(error, fallback);
    }
    const message = record.message ?? record.msg;
    if (message !== undefined) {
      return formatApiErrorMessage(message, fallback);
    }
    return safeStringify(data, fallback);
  }
  return fallback;
}

function formatValidationItem(item: unknown): string {
  if (!item || typeof item !== "object") {
    return formatApiErrorMessage(item, "");
  }
  const record = item as Record<string, unknown>;
  const message = record.msg ?? record.message ?? record.detail;
  const text = formatApiErrorMessage(message, "");
  if (!text) {
    return safeStringify(item, "");
  }
  const location = formatValidationLocation(record.loc);
  return location ? `${location}: ${text}` : text;
}

function formatValidationLocation(value: unknown): string {
  if (!Array.isArray(value)) {
    return "";
  }
  return value
    .filter((part) => part !== "body" && part !== "query" && part !== "path")
    .map((part) => String(part))
    .filter(Boolean)
    .join(".");
}

function safeStringify(value: unknown, fallback: string): string {
  try {
    const text = JSON.stringify(value);
    return text && text !== "{}" ? text : fallback;
  } catch {
    return fallback;
  }
}

export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const isFormData = options.body instanceof FormData;
  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...options,
    credentials: "include",
    headers: isFormData
      ? options.headers
      : {
          "Content-Type": "application/json",
          ...options.headers,
        },
  });
  if (!response.ok) {
    const text = await response.text();
    let message = "Request failed";
    if (text) {
      try {
        message = formatApiErrorMessage(JSON.parse(text), message);
      } catch {
        message = text;
      }
    }
    throw new ApiError(response.status, message);
  }
  return response;
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await apiFetch(path, options);
  const text = await response.text();
  const data = text ? JSON.parse(text) : null;
  return data as T;
}
