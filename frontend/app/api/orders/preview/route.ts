import { NextRequest } from "next/server";

import {
  createOrderPreview,
  dismissPendingOrderPreview,
} from "@/lib/server/order-confirmation";

export async function POST(request: NextRequest) {
  return createOrderPreview(request);
}

export async function DELETE(request: NextRequest) {
  return dismissPendingOrderPreview(request);
}
