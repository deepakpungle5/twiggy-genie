import { NextRequest } from "next/server";

import { proxyJsonMutation } from "@/lib/server/backend-proxy";
import { validateCartItem } from "@/lib/server/validation";

export async function POST(request: NextRequest) {
  return proxyJsonMutation(
    request,
    "/api/cart/items",
    "POST",
    validateCartItem,
  );
}
