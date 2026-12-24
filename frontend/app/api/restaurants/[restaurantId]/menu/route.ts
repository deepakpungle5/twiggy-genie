import { NextRequest, NextResponse } from "next/server";

import { proxyGet } from "@/lib/server/backend-proxy";
import { isUuid } from "@/lib/server/validation";

type RouteContext = {
  params: Promise<{ restaurantId: string }>;
};

export async function GET(request: NextRequest, context: RouteContext) {
  const { restaurantId } = await context.params;
  if (!isUuid(restaurantId)) {
    return NextResponse.json({ detail: "Invalid restaurant ID." }, { status: 422 });
  }
  return proxyGet(
    request,
    `/api/restaurants/${restaurantId}/menu`,
    false,
  );
}
