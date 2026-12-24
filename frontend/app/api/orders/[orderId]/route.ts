import { NextRequest, NextResponse } from "next/server";

import { proxyGet } from "@/lib/server/backend-proxy";
import { isUuid } from "@/lib/server/validation";

type RouteContext = {
  params: Promise<{ orderId: string }>;
};

export async function GET(request: NextRequest, context: RouteContext) {
  const { orderId } = await context.params;
  if (!isUuid(orderId)) {
    return NextResponse.json({ detail: "Invalid order ID." }, { status: 422 });
  }
  return proxyGet(request, `/api/orders/${orderId}`);
}
