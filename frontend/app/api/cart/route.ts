import { NextRequest } from "next/server";

import { proxyGet, proxyMutation } from "@/lib/server/backend-proxy";

export async function GET(request: NextRequest) {
  return proxyGet(request, "/api/cart");
}

export async function DELETE(request: NextRequest) {
  return proxyMutation(request, "/api/cart", "DELETE");
}
