import { NextRequest } from "next/server";

import { proxyJsonMutation } from "@/lib/server/backend-proxy";
import { validateSignup } from "@/lib/server/validation";

export async function POST(request: NextRequest) {
  return proxyJsonMutation(
    request,
    "/api/auth/signup",
    "POST",
    validateSignup,
    { authenticated: false, setSessionCookie: true },
  );
}
