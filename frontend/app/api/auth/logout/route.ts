import { NextRequest } from "next/server";

import {
  clearSessionCookie,
  csrfError,
} from "@/lib/server/backend-proxy";

export async function POST(request: NextRequest) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  return clearSessionCookie();
}
