import { NextRequest } from "next/server";

import { proxyGet } from "@/lib/server/backend-proxy";

export async function GET(request: NextRequest) {
  return proxyGet(request, "/api/restaurants", false);
}
