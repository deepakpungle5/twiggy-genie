import { NextRequest } from "next/server";

import { proxyJsonMutation } from "@/lib/server/backend-proxy";
import { validateLogin } from "@/lib/server/validation";

export async function POST(request: NextRequest) {
  return proxyJsonMutation(
    request,
    "/api/auth/login",
    "POST",
    validateLogin,
    { authenticated: false, setSessionCookie: true },
  );
}
