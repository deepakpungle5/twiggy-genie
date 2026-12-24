import { NextRequest } from "next/server";

import { proxyJsonMutation } from "@/lib/server/backend-proxy";
import { validateEvaluationProfile } from "@/lib/server/validation";

export async function POST(request: NextRequest) {
  return proxyJsonMutation(
    request,
    "/api/eval/token",
    "POST",
    validateEvaluationProfile,
    { authenticated: false, setSessionCookie: true },
  );
}
