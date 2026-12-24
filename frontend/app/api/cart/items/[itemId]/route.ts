import { NextRequest, NextResponse } from "next/server";

import {
  csrfError,
  proxyJsonMutation,
  proxyMutation,
} from "@/lib/server/backend-proxy";
import { isUuid, validateQuantityUpdate } from "@/lib/server/validation";

type RouteContext = {
  params: Promise<{ itemId: string }>;
};

export async function PATCH(request: NextRequest, context: RouteContext) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const { itemId } = await context.params;
  if (!isUuid(itemId)) {
    return NextResponse.json({ detail: "Invalid cart item ID." }, { status: 422 });
  }
  return proxyJsonMutation(
    request,
    `/api/cart/items/${itemId}`,
    "PATCH",
    validateQuantityUpdate,
  );
}

export async function DELETE(request: NextRequest, context: RouteContext) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const { itemId } = await context.params;
  if (!isUuid(itemId)) {
    return NextResponse.json({ detail: "Invalid cart item ID." }, { status: 422 });
  }
  return proxyMutation(request, `/api/cart/items/${itemId}`, "DELETE");
}
