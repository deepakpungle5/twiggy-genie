import { NextRequest } from "next/server";

import { createOrderPreview } from "@/lib/server/order-confirmation";

export async function POST(request: NextRequest) {
  return createOrderPreview(request);
}
