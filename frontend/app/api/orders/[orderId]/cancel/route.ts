import { NextRequest, NextResponse } from "next/server";

import { csrfError, proxyMutation } from "@/lib/server/backend-proxy";
import { isUuid } from "@/lib/server/validation";

type RouteContext = {
  params: Promise<{ orderId: string }>;
};

export async function POST(request: NextRequest, context: RouteContext) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const { orderId } = await context.params;
  if (!isUuid(orderId)) {
    return NextResponse.json({ detail: "Invalid order ID." }, { status: 422 });
  }
  return proxyMutation(
    request,
    `/api/orders/${orderId}/cancel`,
    "POST",
  );
}
