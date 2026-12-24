import { NextRequest } from "next/server";

import {
  proxyGet,
  proxyJsonMutation,
} from "@/lib/server/backend-proxy";
import { validateChatAllergenSafetyUpdate } from "@/lib/server/validation";

export async function GET(request: NextRequest) {
  return proxyGet(request, "/api/auth/allergen-safety");
}

export async function POST(request: NextRequest) {
  return proxyJsonMutation(
    request,
    "/api/auth/allergen-safety",
    "POST",
    validateChatAllergenSafetyUpdate,
  );
}
