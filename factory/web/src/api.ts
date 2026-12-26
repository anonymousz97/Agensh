export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function api<T>(
  path: string,
  body?: unknown,
  method?: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch("/api" + path, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    credentials: "same-origin",
    signal,
    headers: { "Content-Type": "application/json", "X-Factory-Request": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  // Even a non-JSON authentication failure must invalidate private views.
  const result = await response.json().catch((error: unknown) => {
    if (!response.ok) throw new ApiError(response.status, response.statusText);
    throw error;
  });
  if (!response.ok)
    throw new ApiError(
      response.status,
      typeof result?.detail === "string"
        ? result.detail
        : JSON.stringify(result?.detail),
    );
  return result as T;
}
