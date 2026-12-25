import { NextRequest } from "next/server";

import {
  clearSessionCookie,
  csrfError,
} from "@/lib/server/backend-proxy";
import { clearPendingOrderCookie } from "@/lib/server/order-confirmation";

export async function POST(request: NextRequest) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const response = clearSessionCookie();
  clearPendingOrderCookie(response);
  return response;
}
