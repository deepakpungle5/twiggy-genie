import { NextRequest } from "next/server";
import { NextResponse } from "next/server";

import { csrfError } from "@/lib/server/backend-proxy";
import { confirmPendingOrder } from "@/lib/server/order-confirmation";

export async function POST(request: NextRequest) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { detail: "Request body must be valid JSON." },
      { status: 400 },
    );
  }
  if (
    typeof body !== "object" ||
    body === null ||
    Array.isArray(body) ||
    !("action" in body) ||
    (body.action !== "confirm" && body.action !== "acknowledge_high_value")
  ) {
    return NextResponse.json(
      { detail: "A valid confirmation action is required." },
      { status: 422 },
    );
  }
  return confirmPendingOrder(request, body.action);
}
