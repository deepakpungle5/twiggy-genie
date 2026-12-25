import { NextRequest } from "next/server";

import {
  proxyGet,
  proxyJsonMutation,
  proxyMutation,
} from "@/lib/server/backend-proxy";
import { clearPendingOrderCookie } from "@/lib/server/order-confirmation";
import { validateChatAllergenSafetyUpdate } from "@/lib/server/validation";

export async function GET(request: NextRequest) {
  return proxyGet(request, "/api/auth/allergen-safety");
}

export async function POST(request: NextRequest) {
  const response = await proxyJsonMutation(
    request,
    "/api/auth/allergen-safety",
    "POST",
    validateChatAllergenSafetyUpdate,
  );
  if (response.ok) {
    clearPendingOrderCookie(response);
  }
  return response;
}

export async function DELETE(request: NextRequest) {
  const response = await proxyMutation(
    request,
    "/api/auth/allergen-safety",
    "DELETE",
  );
  if (response.ok) {
    clearPendingOrderCookie(response);
  }
  return response;
}
