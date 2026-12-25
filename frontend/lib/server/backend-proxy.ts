import { NextRequest, NextResponse } from "next/server";

import { isTrustedOrigin } from "@/lib/server/origin";

export const SESSION_COOKIE = "twiggy_session";

type RequestMethod = "GET" | "POST" | "PATCH" | "DELETE";
type ProxyOptions = {
  authenticated?: boolean;
  setSessionCookie?: boolean;
};

function errorResponse(status: number, detail: string) {
  return NextResponse.json({ detail }, { status });
}

function originForDiagnostics(value: string | null | undefined) {
  if (!value) {
    return "<missing>";
  }

  try {
    return new URL(value).origin;
  } catch {
    return "<invalid>";
  }
}

function trustedOriginFailure(request: NextRequest) {
  const requestOrigin = request.headers.get("origin");
  const appOrigin = process.env.APP_ORIGIN;
  const allowed = isTrustedOrigin(requestOrigin, appOrigin);

  if (process.env.NODE_ENV === "development") {
    console.info("[origin-validation]", {
      requestOrigin: originForDiagnostics(requestOrigin),
      appOrigin: originForDiagnostics(appOrigin),
      allowed,
    });
  }

  if (!allowed) {
    return errorResponse(403, "Request origin is not allowed.");
  }
  return null;
}

function safeBackendError(payload: unknown): string {
  if (
    typeof payload === "object" &&
    payload !== null &&
    "detail" in payload
  ) {
    const detail = payload.detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail)) {
      return detail
        .map((item) => {
          if (typeof item !== "object" || item === null) {
            return "Invalid input.";
          }
          const entry = item as { loc?: unknown; msg?: unknown };
          const location = Array.isArray(entry.loc)
            ? entry.loc.filter((part) => typeof part === "string").join(".")
            : "";
          const message =
            typeof entry.msg === "string" ? entry.msg : "Invalid input.";
          return location ? `${location}: ${message}` : message;
        })
        .join(" ");
    }
  }
  return "The request could not be completed.";
}

function backendUrl(path: string, search = ""): URL {
  const configured = process.env.BACKEND_URL;
  if (!configured) {
    throw new Error("BACKEND_URL is not configured.");
  }
  const base = new URL(configured);
  if (!["http:", "https:"].includes(base.protocol) || base.pathname !== "/") {
    throw new Error("BACKEND_URL must be an HTTP origin.");
  }
  const target = new URL(path.replace(/^\/+/, ""), base);
  target.search = search;
  return target;
}

async function callBackend(
  request: NextRequest,
  path: string,
  method: RequestMethod,
  body: unknown,
  options: ProxyOptions = {},
): Promise<NextResponse> {
  const authenticated = options.authenticated ?? true;
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  if (authenticated && !token) {
    return errorResponse(401, "Please sign in to continue.");
  }

  let url: URL;
  try {
    url = backendUrl(
      path,
      method === "GET" ? new URL(request.url).search : "",
    );
  } catch {
    return errorResponse(503, "Backend service is not configured.");
  }

  const headers = new Headers({ Accept: "application/json" });
  if (body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (authenticated && token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let backendResponse: Response;
  try {
    backendResponse = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(30_000),
    });
  } catch {
    return errorResponse(503, "Backend service is unavailable.");
  }

  const responseText = await backendResponse.text();
  let payload: unknown = null;
  if (responseText) {
    try {
      payload = JSON.parse(responseText);
    } catch {
      payload = null;
    }
  }

  if (!backendResponse.ok) {
    if (backendResponse.status >= 500) {
      return errorResponse(502, "The backend service could not complete the request.");
    }
    const response = errorResponse(
      backendResponse.status,
      safeBackendError(payload),
    );
    if (backendResponse.status === 429) {
      const retryAfter = backendResponse.headers.get("retry-after");
      if (retryAfter && /^\d{1,10}$/.test(retryAfter)) {
        response.headers.set("Retry-After", retryAfter);
      }
    }
    return response;
  }

  if (options.setSessionCookie) {
    if (
      typeof payload !== "object" ||
      payload === null ||
      !("access_token" in payload) ||
      typeof payload.access_token !== "string" ||
      !("expires_in" in payload) ||
      typeof payload.expires_in !== "number" ||
      !Number.isFinite(payload.expires_in) ||
      payload.expires_in <= 0
    ) {
      return errorResponse(502, "Authentication service returned an invalid response.");
    }

    const response = NextResponse.json({ ok: true });
    response.cookies.set(SESSION_COOKIE, payload.access_token, {
      httpOnly: true,
      secure: process.env.NODE_ENV === "production",
      sameSite: "lax",
      path: "/",
      maxAge: Math.floor(payload.expires_in),
    });
    return response;
  }

  return NextResponse.json(payload, { status: backendResponse.status });
}

export async function proxyGet(
  request: NextRequest,
  path: string,
  authenticated = true,
) {
  return callBackend(request, path, "GET", undefined, { authenticated });
}

export async function proxyMutation(
  request: NextRequest,
  path: string,
  method: Exclude<RequestMethod, "GET">,
  options: ProxyOptions = {},
) {
  const originFailure = trustedOriginFailure(request);
  if (originFailure) {
    return originFailure;
  }
  return callBackend(request, path, method, undefined, options);
}

export async function proxyJsonMutation(
  request: NextRequest,
  path: string,
  method: Exclude<RequestMethod, "GET">,
  validate: (body: unknown) => string | null,
  options: ProxyOptions = {},
) {
  const originFailure = trustedOriginFailure(request);
  if (originFailure) {
    return originFailure;
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return errorResponse(400, "Request body must be valid JSON.");
  }

  const validationError = validate(body);
  if (validationError) {
    return errorResponse(422, validationError);
  }
  return proxyJsonPayloadMutation(request, path, method, body, options);
}

export async function proxyJsonPayloadMutation(
  request: NextRequest,
  path: string,
  method: Exclude<RequestMethod, "GET">,
  body: unknown,
  options: ProxyOptions = {},
) {
  const originFailure = trustedOriginFailure(request);
  if (originFailure) {
    return originFailure;
  }
  return callBackend(request, path, method, body, options);
}

export function clearSessionCookie() {
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, "", {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  return response;
}

export function csrfError(request: NextRequest) {
  return trustedOriginFailure(request);
}
