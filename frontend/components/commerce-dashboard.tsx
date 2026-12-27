"use client";

import {
  ArrowDown,
  ArrowUp,
  Ban,
  Bot,
  Check,
  Clock3,
  LoaderCircle,
  LogOut,
  MapPin,
  MessageCircle,
  Minus,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShoppingBag,
  Star,
  Utensils,
  X,
} from "lucide-react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { useChat } from "@ai-sdk/react";
import { useRouter } from "next/navigation";
import {
  BrandNavbar,
  CatalogPagination,
  nextVisibleRestaurantCount,
  ProfileDetails,
  RESTAURANT_PAGE_SIZE,
  visibleCatalogResults,
} from "@/components/dashboard-ui";
import { UNSUPPORTED_ALLERGEN_CLEAR_WARNING } from "@/lib/allergen-safety";
import { boundUIChatHistory } from "@/lib/chat-history";
import {
  FormEvent,
  UIEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

type UserProfile = {
  id: string;
  name: string | null;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  city: string;
  budget: number | null;
  email: string | null;
};

type RestaurantHit = {
  id: string;
  name: string;
  city: string;
  cuisine: string | null;
  rating: number | null;
  is_open: boolean;
  price_band: number | null;
  delivery_fee: number | null;
  estimated_delivery_minutes: number | null;
  dishes: DishHit[];
};

type AdditionalDietaryFilter = "profile" | "veg" | "jain" | "eggetarian";

type DishHit = {
  dish_id: string;
  name: string;
  price: number;
  spice_level: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  eta_minutes: number;
};

type MenuDish = {
  id: string;
  name: string;
  category: string | null;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number | null;
  available: boolean;
  eta_minutes: number;
};

type CartItem = {
  id: string;
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
};

type Cart = {
  id: string | null;
  restaurant_id: string | null;
  items: CartItem[];
  total: number;
  delivery_fee: number;
  exclude_allergens: string[];
  max_total: number | null;
};

type Preview = {
  expires_at: string;
  restaurant_id: string;
  subtotal: number;
  delivery_fee: number;
  total_amount: number;
  delivery_eta_minutes: number;
  items: CartItem[];
  high_value: boolean;
  over_budget: boolean;
};

type Order = {
  id: string;
  restaurant_id: string;
  restaurant_name: string;
  status:
    | "PLACED"
    | "ACCEPTED"
    | "PREPARING"
    | "OUT_FOR_DELIVERY"
    | "DELIVERED"
    | "CANCELLED";
  delivery_eta_minutes: number;
  total_amount: number;
  created_at: string;
  items: CartItem[];
};

const SUPPORTED_ALLERGENS = [
  ["dairy", "Dairy"],
  ["gluten", "Gluten"],
  ["soy", "Soy"],
  ["peanut", "Peanut"],
  ["tree_nut", "Tree nuts"],
  ["egg", "Egg"],
  ["shellfish", "Shellfish"],
] as const;

const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function finiteNumber(value: unknown): number | null {
  if (typeof value !== "number" && typeof value !== "string") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function isPresent<T>(value: T | null): value is T {
  return value !== null;
}

function structuredToolResult(value: unknown, depth = 0): unknown {
  if (depth > 4) return null;
  if (typeof value === "string") {
    try {
      return structuredToolResult(JSON.parse(value), depth + 1);
    } catch {
      return null;
    }
  }
  if (Array.isArray(value)) {
    for (const part of value) {
      const result = structuredToolResult(part, depth + 1);
      if (result !== null) return result;
    }
    return null;
  }
  if (!isRecord(value)) return null;
  if (Array.isArray(value.items)) return value;
  if (typeof value.text === "string") {
    const result = structuredToolResult(value.text, depth + 1);
    if (result !== null) return result;
  }
  if ("structuredContent" in value) {
    const result = structuredToolResult(value.structuredContent, depth + 1);
    if (result !== null) return result;
  }
  if (Array.isArray(value.content)) {
    for (const part of value.content) {
      if (isRecord(part) && typeof part.text === "string") {
        const result = structuredToolResult(part.text, depth + 1);
        if (result !== null) return result;
      }
    }
  }
  return null;
}

function parseRestaurantHits(value: unknown): RestaurantHit[] {
  value = structuredToolResult(value) ?? value;
  if (!isRecord(value) || !Array.isArray(value.items)) return [];
  return value.items.flatMap((candidate): RestaurantHit[] => {
    if (
      !isRecord(candidate) ||
      typeof candidate.id !== "string" ||
      typeof candidate.name !== "string" ||
      typeof candidate.city !== "string" ||
      typeof candidate.is_open !== "boolean" ||
      (candidate.dishes !== undefined && !Array.isArray(candidate.dishes))
    ) {
      return [];
    }
    const dishes = (Array.isArray(candidate.dishes) ? candidate.dishes : []).flatMap((entry): DishHit[] => {
      if (
        !isRecord(entry) ||
        typeof entry.dish_id !== "string" ||
        typeof entry.name !== "string" ||
        !["veg", "egg", "nonveg"].includes(String(entry.veg_type)) ||
        typeof entry.jain_friendly !== "boolean" ||
        !Array.isArray(entry.allergens) ||
        !entry.allergens.every((item) => typeof item === "string")
      ) {
        return [];
      }
      const price = finiteNumber(entry.price);
      const eta = finiteNumber(entry.eta_minutes);
      const spice = finiteNumber(entry.spice_level);
      if (price === null || eta === null || spice === null) return [];
      return [
        {
          dish_id: entry.dish_id,
          name: entry.name,
          price,
          spice_level: spice,
          veg_type: entry.veg_type as DishHit["veg_type"],
          jain_friendly: entry.jain_friendly,
          allergens: entry.allergens,
          eta_minutes: eta,
        },
      ];
    });
    return [
      {
        id: candidate.id,
        name: candidate.name,
        city: candidate.city,
        cuisine: typeof candidate.cuisine === "string" ? candidate.cuisine : null,
        rating: finiteNumber(candidate.rating),
        is_open: candidate.is_open,
        price_band:
          typeof candidate.price_band === "number" &&
          Number.isInteger(candidate.price_band)
            ? candidate.price_band
            : null,
        delivery_fee: finiteNumber(candidate.delivery_fee),
        estimated_delivery_minutes: finiteNumber(
          candidate.estimated_delivery_minutes,
        ),
        dishes,
      },
    ];
  });
}

function parseMenu(value: unknown): MenuDish[] {
  if (!isRecord(value) || !Array.isArray(value.items)) return [];
  return value.items.flatMap((entry): MenuDish[] => {
    if (
      !isRecord(entry) ||
      typeof entry.id !== "string" ||
      typeof entry.name !== "string" ||
      !["veg", "egg", "nonveg"].includes(String(entry.veg_type)) ||
      typeof entry.jain_friendly !== "boolean" ||
      !Array.isArray(entry.allergens) ||
      !entry.allergens.every((item) => typeof item === "string") ||
      typeof entry.available !== "boolean"
    ) {
      return [];
    }
    const price = finiteNumber(entry.price);
    const prep = finiteNumber(entry.prep_minutes);
    const eta = finiteNumber(entry.eta_minutes);
    if (price === null || prep === null || eta === null) return [];
    return [
      {
        id: entry.id,
        name: entry.name,
        category: typeof entry.category === "string" ? entry.category : null,
        veg_type: entry.veg_type as MenuDish["veg_type"],
        jain_friendly: entry.jain_friendly,
        allergens: entry.allergens,
        price,
        prep_minutes: prep,
        rating: finiteNumber(entry.rating),
        available: entry.available,
        eta_minutes: eta,
      },
    ];
  });
}

function parseCartItem(value: unknown): CartItem | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.dish_id !== "string" ||
    typeof value.dish_name !== "string" ||
    typeof value.quantity !== "number" ||
    !Number.isInteger(value.quantity) ||
    value.quantity < 1
  ) {
    return null;
  }
  const unitPrice = finiteNumber(value.unit_price);
  const lineTotal = finiteNumber(value.line_total);
  if (unitPrice === null || lineTotal === null) return null;
  return {
    id: value.id,
    dish_id: value.dish_id,
    dish_name: value.dish_name,
    quantity: value.quantity,
    unit_price: unitPrice,
    line_total: lineTotal,
  };
}

function parseCart(value: unknown): Cart | null {
  if (
    !isRecord(value) ||
    !Array.isArray(value.items) ||
    !Array.isArray(value.exclude_allergens)
  ) {
    return null;
  }
  const total = finiteNumber(value.total);
  const deliveryFee = finiteNumber(value.delivery_fee);
  const maxTotal =
    value.max_total === null ? null : finiteNumber(value.max_total);
  const items = value.items.map(parseCartItem);
  const validItems = items.filter(isPresent);
  if (
    total === null ||
    deliveryFee === null ||
    (value.id !== null && typeof value.id !== "string") ||
    (value.restaurant_id !== null && typeof value.restaurant_id !== "string") ||
    (value.max_total !== null && maxTotal === null) ||
    validItems.length !== items.length ||
    !value.exclude_allergens.every((item) => typeof item === "string")
  ) {
    return null;
  }
  return {
    id: typeof value.id === "string" ? value.id : null,
    restaurant_id:
      typeof value.restaurant_id === "string" ? value.restaurant_id : null,
    items: validItems,
    total,
    delivery_fee: deliveryFee,
    exclude_allergens: value.exclude_allergens as string[],
    max_total: maxTotal,
  };
}

function parseOrder(value: unknown): Order | null {
  const statuses = [...ORDER_STEPS, "CANCELLED"];
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.restaurant_id !== "string" ||
    typeof value.restaurant_name !== "string" ||
    typeof value.status !== "string" ||
    !statuses.includes(value.status as (typeof statuses)[number]) ||
    typeof value.created_at !== "string" ||
    !Array.isArray(value.items)
  ) {
    return null;
  }
  const deliveryEta = finiteNumber(value.delivery_eta_minutes);
  const total = finiteNumber(value.total_amount);
  const items = value.items.map(parseCartItem);
  const validItems = items.filter(isPresent);
  if (
    deliveryEta === null ||
    total === null ||
    validItems.length !== items.length
  ) {
    return null;
  }
  return {
    id: value.id,
    restaurant_id: value.restaurant_id,
    restaurant_name: value.restaurant_name,
    status: value.status as Order["status"],
    delivery_eta_minutes: deliveryEta,
    total_amount: total,
    created_at: value.created_at,
    items: validItems,
  };
}

function isCompatible(
  dish: Pick<MenuDish, "veg_type" | "jain_friendly" | "allergens">,
  profile: UserProfile,
  cartAllergens: string[] = [],
  additionalDiet: AdditionalDietaryFilter = "profile",
) {
  const excluded = new Set([
    ...profile.allergens.map((item) => item.toLowerCase()),
    ...cartAllergens.map((item) => item.toLowerCase()),
  ]);
  if (dish.allergens.some((allergen) => excluded.has(allergen.toLowerCase()))) {
    return false;
  }
  if (
    (profile.diet === "veg" || profile.diet === "jain") &&
    (dish.veg_type !== "veg" || dish.allergens.includes("egg"))
  ) {
    return false;
  }
  if (profile.diet === "jain" && !dish.jain_friendly) return false;
  if (profile.diet === "eggetarian" && dish.veg_type === "nonveg") return false;
  if (
    (additionalDiet === "veg" || additionalDiet === "jain") &&
    (dish.veg_type !== "veg" || dish.allergens.includes("egg"))
  ) {
    return false;
  }
  if (additionalDiet === "jain" && !dish.jain_friendly) return false;
  if (additionalDiet === "eggetarian" && dish.veg_type === "nonveg") {
    return false;
  }
  return true;
}

function readToolPart(part: unknown) {
  if (!isRecord(part) || typeof part.type !== "string") return null;
  if (!part.type.startsWith("tool-")) return null;
  const toolName = part.type.slice(5).replaceAll("_", " ");
  return { toolName, output: part.output };
}

function parsePreview(value: unknown): Preview | null {
  if (
    !isRecord(value) ||
    typeof value.expires_at !== "string" ||
    !Number.isFinite(Date.parse(value.expires_at)) ||
    typeof value.restaurant_id !== "string" ||
    typeof value.high_value !== "boolean" ||
    typeof value.over_budget !== "boolean" ||
    !Array.isArray(value.items)
  ) {
    return null;
  }
  const subtotal = finiteNumber(value.subtotal);
  const deliveryFee = finiteNumber(value.delivery_fee);
  const totalAmount = finiteNumber(value.total_amount);
  const deliveryEta = finiteNumber(value.delivery_eta_minutes);
  const items = value.items.map(parseCartItem);
  const validItems = items.filter(isPresent);
  if (
    subtotal === null ||
    subtotal < 0 ||
    deliveryFee === null ||
    deliveryFee < 0 ||
    totalAmount === null ||
    totalAmount < 0 ||
    deliveryEta === null ||
    deliveryEta < 1 ||
    !Number.isInteger(deliveryEta) ||
    validItems.length !== items.length ||
    validItems.length === 0
  ) {
    return null;
  }
  return {
    expires_at: value.expires_at,
    restaurant_id: value.restaurant_id,
    subtotal,
    delivery_fee: deliveryFee,
    total_amount: totalAmount,
    delivery_eta_minutes: deliveryEta,
    items: validItems,
    high_value: value.high_value,
    over_budget: value.over_budget,
  };
}

function currency(value: number) {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(value);
}

function formatTimestamp(value: string) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "time unavailable";
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(timestamp);
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function errorDetail(value: unknown, fallback: string) {
  return isRecord(value) && typeof value.detail === "string"
    ? value.detail
    : fallback;
}

function compatibleHit(
  dish: DishHit,
  profile: UserProfile,
  cartAllergens: string[],
  additionalDiet: AdditionalDietaryFilter,
) {
  return isCompatible(dish, profile, cartAllergens, additionalDiet);
}

export function CommerceDashboard() {
  const router = useRouter();
  const chatThreadRef = useRef<HTMLDivElement>(null);
  const followLatestMessage = useRef(true);
  const transport = useMemo(
    () =>
      new DefaultChatTransport({
        api: "/api/chat",
        prepareSendMessagesRequest({ messages, body }) {
          return {
            body: {
              ...(body ?? {}),
              messages: boundUIChatHistory(messages, undefined, body ?? {}),
            },
          };
        },
      }),
    [],
  );
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [additionalDiet, setAdditionalDiet] =
    useState<AdditionalDietaryFilter>("profile");
  const [profileError, setProfileError] = useState("");
  const [allergenSafety, setAllergenSafety] = useState<boolean | null>(null);
  const [unsupportedAllergens, setUnsupportedAllergens] = useState<string[]>([]);
  const [allergenSafetyError, setAllergenSafetyError] = useState("");
  const [allergenClearBusy, setAllergenClearBusy] = useState(false);
  const [allergenClearStatus, setAllergenClearStatus] = useState("");
  const [cart, setCart] = useState<Cart | null>(null);
  const [cartError, setCartError] = useState("");
  const [loadingCart, setLoadingCart] = useState(false);
  const [cartBusy, setCartBusy] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewDismissBusy, setPreviewDismissBusy] = useState(false);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [needsHighValueAck, setNeedsHighValueAck] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(true);
  const [ordersError, setOrdersError] = useState("");
  const [cancellingOrderId, setCancellingOrderId] = useState("");
  const [cancelError, setCancelError] = useState("");
  const [logoutError, setLogoutError] = useState("");
  const [restaurantQuery, setRestaurantQuery] = useState("");
  const [dishQuery, setDishQuery] = useState("");
  const [cuisineQuery, setCuisineQuery] = useState("");
  const [minimumRating, setMinimumRating] = useState("");
  const [maximumEta, setMaximumEta] = useState("");
  const [vegOnly, setVegOnly] = useState(false);
  const [under300, setUnder300] = useState(false);
  const [under30Minutes, setUnder30Minutes] = useState(false);
  const [openNow, setOpenNow] = useState(true);
  const [restaurantResults, setRestaurantResults] = useState<RestaurantHit[]>([]);
  const [restaurantTotal, setRestaurantTotal] = useState(0);
  const [visibleRestaurantCount, setVisibleRestaurantCount] =
    useState(RESTAURANT_PAGE_SIZE);
  const [activeSidebarTab, setActiveSidebarTab] = useState<"cart" | "profile">("cart");
  const [restaurantSearchAttempted, setRestaurantSearchAttempted] =
    useState(false);
  const [restaurantSearchLoading, setRestaurantSearchLoading] = useState(false);
  const [restaurantSearchError, setRestaurantSearchError] = useState("");
  const [openMenus, setOpenMenus] = useState<Record<string, MenuDish[]>>({});
  const [menuLoading, setMenuLoading] = useState<Record<string, boolean>>({});
  const [menuErrors, setMenuErrors] = useState<Record<string, string>>({});
  const [allergenChoice, setAllergenChoice] = useState("");
  const [chatInput, setChatInput] = useState("");
  const {
    messages,
    setMessages,
    sendMessage,
    regenerate,
    status: chatStatus,
    error: chatError,
    clearError: clearChatError,
  } = useChat({ transport });
  useEffect(() => {
    const thread = chatThreadRef.current;
    if (thread && followLatestMessage.current) {
      thread.scrollTop = thread.scrollHeight;
    }
  }, [messages, chatStatus]);

  const refreshCart = useCallback(async () => {
    setLoadingCart(true);
    try {
      const response = await fetch("/api/cart", { cache: "no-store" });
      const payload = await readJson(response);
      if (response.status === 401) {
        router.replace("/login");
        return;
      }
      if (!response.ok || !isRecord(payload)) {
        throw new Error(errorDetail(payload, "Your cart could not be loaded."));
      }
      const parsedCart = parseCart(payload);
      if (!parsedCart) throw new Error("The cart service returned invalid data.");
      setCart(parsedCart);
      setCartError("");
    } catch (error) {
      setCartError(
        error instanceof Error ? error.message : "Your cart could not be loaded.",
      );
    } finally {
      setLoadingCart(false);
    }
  }, [router]);

  const refreshOrders = useCallback(async () => {
    setOrdersLoading(true);
    try {
      const response = await fetch("/api/orders?offset=0&limit=20", {
        cache: "no-store",
      });
      const payload = await readJson(response);
      if (response.status === 401) {
        router.replace("/login");
        return;
      }
      if (!response.ok || !isRecord(payload) || !Array.isArray(payload.items)) {
        throw new Error(errorDetail(payload, "Order tracking is unavailable."));
      }
      const parsedOrders = payload.items.map(parseOrder);
      const validOrders = parsedOrders.filter(isPresent);
      if (validOrders.length !== parsedOrders.length) {
        throw new Error("Order tracking returned incomplete order details.");
      }
      setOrders(validOrders);
      setOrdersError("");
    } catch (error) {
      setOrdersError(
        error instanceof Error ? error.message : "Order tracking is unavailable.",
      );
    } finally {
      setOrdersLoading(false);
    }
  }, [router]);

  const searchRestaurants = useCallback(
    async (event?: FormEvent<HTMLFormElement>, append = false) => {
      event?.preventDefault();
      if (!profile || allergenSafety !== false) return false;
      setRestaurantSearchAttempted(true);
      setRestaurantSearchLoading(true);
      setRestaurantSearchError("");
      if (!append) {
        setVisibleRestaurantCount(RESTAURANT_PAGE_SIZE);
        setRestaurantResults([]);
        setRestaurantTotal(0);
      }
      const offset = append ? restaurantResults.length : 0;
      const params = new URLSearchParams({
        city: profile.city,
        limit: String(RESTAURANT_PAGE_SIZE),
        offset: String(offset),
      });
      if (openNow) params.set("is_open", "true");
      if (restaurantQuery.trim()) params.set("search", restaurantQuery.trim());
      if (dishQuery.trim()) params.set("dish_search", dishQuery.trim());
      if (cuisineQuery.trim()) params.set("cuisine", cuisineQuery.trim());
      if (minimumRating) params.set("minimum_rating", minimumRating);
      if (under300) params.set("max_dish_price_exclusive", "300");
      if (under30Minutes) params.set("max_delivery_eta", "29");
      else if (maximumEta) params.set("max_delivery_eta", maximumEta);
      if (
        vegOnly ||
        profile.diet === "veg" ||
        profile.diet === "jain" ||
        additionalDiet === "veg" ||
        additionalDiet === "jain"
      ) {
        params.set("vegetarian", "true");
      }
      try {
        const response = await fetch(`/api/restaurants?${params.toString()}`, {
          cache: "no-store",
        });
        const payload = await readJson(response);
        if (response.status === 401) {
          router.replace("/login");
          return;
        }
        if (!response.ok || !isRecord(payload) || !Array.isArray(payload.items)) {
          throw new Error(
            errorDetail(payload, "Restaurant discovery is unavailable."),
          );
        }
        const total = finiteNumber(payload.total);
        const responseOffset = finiteNumber(payload.offset);
        if (
          total === null ||
          !Number.isInteger(total) ||
          total < 0 ||
          responseOffset !== offset
        ) {
          throw new Error("Restaurant discovery returned invalid pagination details.");
        }
        const parsed = parseRestaurantHits(payload);
        setRestaurantResults((current) =>
          append ? [...current, ...parsed] : parsed,
        );
        setRestaurantTotal(total);
        return true;
      } catch (error) {
        if (!append) {
          setRestaurantResults([]);
          setRestaurantTotal(0);
        }
        setRestaurantSearchError(
          error instanceof Error
            ? error.message
            : "Restaurant discovery is unavailable.",
        );
        return false;
      } finally {
        setRestaurantSearchLoading(false);
      }
    },
    [
      additionalDiet,
      allergenSafety,
      cuisineQuery,
      dishQuery,
      maximumEta,
      minimumRating,
      openNow,
      profile,
      restaurantQuery,
      restaurantResults.length,
      router,
      under300,
      under30Minutes,
      vegOnly,
    ],
  );

  const refreshAllergenSafety = useCallback(async () => {
    try {
      const response = await fetch("/api/auth/allergen-safety", {
        cache: "no-store",
      });
      const payload = await readJson(response);
      if (response.status === 401) {
        router.replace("/login");
        return;
      }
      if (
        !response.ok ||
        !isRecord(payload) ||
        typeof payload.blocked !== "boolean" ||
        !Array.isArray(payload.unsupported_allergens) ||
        !payload.unsupported_allergens.every(
          (item) => typeof item === "string",
        )
      ) {
        throw new Error(errorDetail(payload, "Allergen safety could not be verified."));
      }
      setAllergenSafety(payload.blocked);
      setUnsupportedAllergens(payload.unsupported_allergens);
      setAllergenSafetyError("");
      if (payload.blocked) {
        setPreview(null);
        setNeedsHighValueAck(false);
      }
    } catch (error) {
      setAllergenSafety(null);
      setAllergenSafetyError(
        error instanceof Error
          ? error.message
          : "Allergen safety could not be verified.",
      );
    }
  }, [router]);

  async function clearUnsupportedAllergenBlock() {
    if (allergenSafety !== true || allergenClearBusy) return;
    if (!window.confirm(UNSUPPORTED_ALLERGEN_CLEAR_WARNING)) return;

    setAllergenClearBusy(true);
    setAllergenClearStatus("");
    try {
      const response = await fetch("/api/auth/allergen-safety", {
        method: "DELETE",
        cache: "no-store",
      });
      const payload = await readJson(response);
      if (
        response.status === 401
      ) {
        router.replace("/login");
        return;
      }
      if (
        !response.ok ||
        !isRecord(payload) ||
        payload.blocked !== false ||
        !Array.isArray(payload.unsupported_allergens) ||
        payload.unsupported_allergens.length !== 0
      ) {
        throw new Error(
          errorDetail(payload, "The unsupported-allergen block could not be cleared."),
        );
      }
      setAllergenSafety(false);
      setUnsupportedAllergens([]);
      setMessages([]);
      setChatInput("");
      setPreview(null);
      setNeedsHighValueAck(false);
      setRestaurantResults([]);
      setRestaurantSearchAttempted(false);
      setRestaurantSearchError("");
      setAllergenClearStatus(
        "A new chat has started. The unsupported-allergen block was cleared at your request. Our data cannot verify this allergen, so do not rely on this system to check for it.",
      );
      await Promise.all([refreshCart(), refreshOrders()]);
    } catch (error) {
      setAllergenClearStatus(
        error instanceof Error
          ? error.message
          : "The unsupported-allergen block could not be cleared.",
      );
    } finally {
      setAllergenClearBusy(false);
    }
  }

  useEffect(() => {
    let active = true;
    async function loadProfile() {
      try {
        const response = await fetch("/api/auth/me", { cache: "no-store" });
        const payload = await readJson(response);
        if (!active) return;
        if (response.status === 401) {
          router.replace("/login");
          return;
        }
        if (
          !response.ok ||
          !isRecord(payload) ||
          typeof payload.id !== "string" ||
          typeof payload.city !== "string" ||
          typeof payload.diet !== "string" ||
          !["veg", "jain", "eggetarian", "nonveg"].includes(payload.diet) ||
          !Array.isArray(payload.allergens) ||
          !payload.allergens.every((item) => typeof item === "string")
        ) {
          throw new Error(errorDetail(payload, "Your profile could not be loaded."));
        }
        const profileName = [payload.name, payload.full_name, payload.display_name].find(
          (value): value is string =>
            typeof value === "string" && value.trim().length > 0,
        );
        setProfile({
          id: payload.id,
          name: profileName?.trim() ?? null,
          diet: payload.diet as UserProfile["diet"],
          allergens: payload.allergens,
          city: payload.city,
          budget: finiteNumber(payload.budget),
          email: typeof payload.email === "string" ? payload.email : null,
        });
        setAdditionalDiet("profile");
      } catch (error) {
        if (active) {
          setProfileError(
            error instanceof Error
              ? error.message
              : "Your profile could not be loaded.",
          );
        }
      }
    }
    void loadProfile();
    return () => {
      active = false;
    };
  }, [router]);

  useEffect(() => {
    if (profile && allergenSafety === false && !restaurantSearchAttempted) {
      void searchRestaurants();
    }
  }, [allergenSafety, profile, restaurantSearchAttempted, searchRestaurants]);

  useEffect(() => {
    if (!profile) return;
    void refreshCart();
    void refreshOrders();
    void refreshAllergenSafety();
    const interval = window.setInterval(() => void refreshOrders(), 20_000);
    return () => window.clearInterval(interval);
  }, [profile, refreshCart, refreshOrders, refreshAllergenSafety]);

  useEffect(() => {
    if (chatStatus !== "ready" || messages.length === 0) return;
    void refreshCart();
    void refreshAllergenSafety();
    setPreview(null);
    setNeedsHighValueAck(false);
  }, [chatStatus, messages.length, refreshAllergenSafety, refreshCart]);

  useEffect(() => {
    if (!preview) {
      setCountdown(0);
      return;
    }
    const update = () =>
      setCountdown(
        Math.max(0, Math.ceil((Date.parse(preview.expires_at) - Date.now()) / 1000)),
      );
    update();
    const interval = window.setInterval(update, 1000);
    return () => window.clearInterval(interval);
  }, [preview]);

  async function addToCart(restaurantId: string, dishId: string) {
    if (allergenSafety !== false || cartBusy) {
      throw new Error(
        allergenSafetyError || "Allergen safety must be verified before adding food.",
      );
    }
    setCartBusy(true);
    try {
      const response = await fetch("/api/cart/items", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          restaurant_id: restaurantId,
          dish_id: dishId,
          quantity: 1,
          mode: "add",
        }),
      });
      const payload = await readJson(response);
      const updatedCart = parseCart(payload);
      if (!response.ok || !updatedCart) {
        throw new Error(errorDetail(payload, "This dish could not be added."));
      }
      setCart(updatedCart);
      setPreview(null);
      setNeedsHighValueAck(false);
      setPreviewError("");
      setCartError("");
    } finally {
      setCartBusy(false);
    }
  }

  async function updateQuantity(itemId: string, quantity: number) {
    if (!cart || quantity < 1 || cartBusy || allergenSafety !== false) return;
    setCartBusy(true);
    setCartError("");
    try {
      const response = await fetch(`/api/cart/items/${itemId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quantity }),
      });
      const payload = await readJson(response);
      const updatedCart = parseCart(payload);
      if (!response.ok || !updatedCart) {
        throw new Error(errorDetail(payload, "The cart quantity could not be updated."));
      }
      setCart(updatedCart);
      setPreview(null);
      setNeedsHighValueAck(false);
    } catch (error) {
      setCartError(
        error instanceof Error ? error.message : "The cart could not be updated.",
      );
    } finally {
      setCartBusy(false);
    }
  }

  async function removeCartItem(itemId: string) {
    if (cartBusy) return;
    setCartBusy(true);
    setCartError("");
    try {
      const response = await fetch(`/api/cart/items/${itemId}`, {
        method: "DELETE",
      });
      const payload = await readJson(response);
      const updatedCart = parseCart(payload);
      if (!response.ok || !updatedCart) {
        throw new Error(errorDetail(payload, "The cart item could not be removed."));
      }
      setCart(updatedCart);
      setPreview(null);
      setNeedsHighValueAck(false);
    } catch (error) {
      setCartError(
        error instanceof Error ? error.message : "The cart could not be updated.",
      );
    } finally {
      setCartBusy(false);
    }
  }

  async function clearCart() {
    if (cartBusy) return;
    if (!window.confirm("Clear all cart items and saved cart allergen exclusions?")) {
      return;
    }
    setCartBusy(true);
    setCartError("");
    try {
      const response = await fetch("/api/cart", { method: "DELETE" });
      const payload = await readJson(response);
      const updatedCart = parseCart(payload);
      if (!response.ok || !updatedCart) {
        throw new Error(errorDetail(payload, "The cart could not be cleared."));
      }
      setCart(updatedCart);
      setPreview(null);
      setNeedsHighValueAck(false);
      setPreviewError("");
    } catch (error) {
      setCartError(
        error instanceof Error ? error.message : "The cart could not be cleared.",
      );
    } finally {
      setCartBusy(false);
    }
  }

  async function addRestriction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!allergenChoice || cartBusy) return;
    setCartBusy(true);
    setCartError("");
    try {
      const response = await fetch("/api/cart/items", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: "set",
          quantity: 0,
          exclude_allergens: [allergenChoice],
        }),
      });
      const payload = await readJson(response);
      const updatedCart = parseCart(payload);
      if (!response.ok || !updatedCart) {
        throw new Error(errorDetail(payload, "The restriction could not be saved."));
      }
      setCart(updatedCart);
      setPreview(null);
      setNeedsHighValueAck(false);
      setAllergenChoice("");
      setOpenMenus({});
    } catch (error) {
      setCartError(
        error instanceof Error ? error.message : "The restriction could not be saved.",
      );
    } finally {
      setCartBusy(false);
    }
  }

  async function loadMenu(restaurantId: string) {
    if (
      allergenSafety !== false ||
      !profile ||
      menuLoading[restaurantId]
    ) return;
    setMenuLoading((current) => ({ ...current, [restaurantId]: true }));
    setMenuErrors((current) => ({ ...current, [restaurantId]: "" }));
    try {
      const params = new URLSearchParams({ available: "true", limit: "50" });
      if (
        profile.diet === "veg" ||
        profile.diet === "jain" ||
        additionalDiet === "veg" ||
        additionalDiet === "jain"
      ) {
        params.set("vegetarian", "true");
      }
      const exclusions = new Set([
        ...profile.allergens,
        ...(cart?.exclude_allergens ?? []),
      ]);
      for (const allergen of exclusions) {
        params.append("exclude_allergens", allergen);
      }
      const response = await fetch(
        `/api/restaurants/${restaurantId}/menu?${params.toString()}`,
        { cache: "no-store" },
      );
      const payload = await readJson(response);
      if (!response.ok) {
        throw new Error(errorDetail(payload, "This menu could not be loaded."));
      }
      setOpenMenus((current) => ({
        ...current,
        [restaurantId]: parseMenu(payload).filter((dish) =>
          isCompatible(
            dish,
            profile,
            cart?.exclude_allergens ?? [],
            additionalDiet,
          ),
        ),
      }));
    } catch (error) {
      setMenuErrors((current) => ({
        ...current,
        [restaurantId]:
          error instanceof Error ? error.message : "This menu could not be loaded.",
      }));
    } finally {
      setMenuLoading((current) => ({ ...current, [restaurantId]: false }));
    }
  }

  async function createPreview() {
    if (allergenSafety !== false) {
      setPreviewError(
        allergenSafetyError || "Allergen safety must be verified before checkout.",
      );
      return;
    }
    setPreviewError("");
    setPreview(null);
    setNeedsHighValueAck(false);
    setPreviewBusy(true);
    try {
      const response = await fetch("/api/orders/preview", { method: "POST" });
      const payload = await readJson(response);
      if (!response.ok || !isRecord(payload)) {
        throw new Error(errorDetail(payload, "A secure order preview is unavailable."));
      }
      const parsedPreview = parsePreview(payload);
      if (!parsedPreview) {
        throw new Error("The preview service returned incomplete order details.");
      }
      setPreview(parsedPreview);
    } catch (error) {
      setPreviewError(
        error instanceof Error ? error.message : "A secure order preview is unavailable.",
      );
    } finally {
      setPreviewBusy(false);
    }
  }

  async function confirmOrder(action: "confirm" | "acknowledge_high_value") {
    if (!preview || countdown <= 0 || allergenSafety !== false) return;
    setConfirmBusy(true);
    setPreviewError("");
    try {
      const response = await fetch("/api/orders/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      const payload = await readJson(response);
      if (response.status === 202 && isRecord(payload)) {
        if (payload.requires_high_value_acknowledgement !== true) {
          throw new Error("The order service returned an invalid acknowledgement state.");
        }
        setNeedsHighValueAck(
          payload.requires_high_value_acknowledgement,
        );
        return;
      }
      if (!response.ok) {
        if (response.status === 409) {
          setPreview(null);
          setNeedsHighValueAck(false);
          await refreshCart();
        }
        throw new Error(
          errorDetail(payload, "The order could not be confirmed. Review the cart and try again."),
        );
      }
      setPreview(null);
      setNeedsHighValueAck(false);
      setCart(null);
      await Promise.all([refreshCart(), refreshOrders()]);
    } catch (error) {
      setPreviewError(
        error instanceof Error
          ? error.message
          : "The order could not be confirmed. Review the cart and try again.",
      );
    } finally {
      setConfirmBusy(false);
    }
  }

  async function dismissPreview() {
    if (!preview || previewDismissBusy || confirmBusy || previewBusy) return;
    setPreviewDismissBusy(true);
    setPreviewError("");
    try {
      const response = await fetch("/api/orders/preview", { method: "DELETE" });
      const payload = await readJson(response);
      if (!response.ok || !isRecord(payload) || payload.dismissed !== true) {
        throw new Error(errorDetail(payload, "The pending preview could not be dismissed."));
      }
      setPreview(null);
      setNeedsHighValueAck(false);
    } catch (error) {
      setPreviewError(
        error instanceof Error
          ? error.message
          : "The pending preview could not be dismissed.",
      );
    } finally {
      setPreviewDismissBusy(false);
    }
  }

  async function cancelOrder(orderId: string) {
    const order = orders.find((item) => item.id === orderId);
    if (!order || !["PLACED", "ACCEPTED"].includes(order.status)) return;
    if (!window.confirm(`Cancel the order from ${order.restaurant_name}?`)) return;
    setCancellingOrderId(orderId);
    setCancelError("");
    try {
      const response = await fetch(`/api/orders/${orderId}/cancel`, {
        method: "POST",
      });
      const payload = await readJson(response);
      const cancelledOrder = parseOrder(payload);
      if (!response.ok || !cancelledOrder) {
        throw new Error(errorDetail(payload, "This order could not be cancelled."));
      }
      setOrders((current) =>
        current.map((item) => item.id === cancelledOrder.id ? cancelledOrder : item),
      );
      await refreshOrders();
    } catch (error) {
      setCancelError(
        error instanceof Error ? error.message : "This order could not be cancelled.",
      );
    } finally {
      setCancellingOrderId("");
    }
  }

  async function logout() {
    setLogoutError("");
    try {
      const response = await fetch("/api/auth/logout", { method: "POST" });
      const payload = await readJson(response);
      if (!response.ok) {
        throw new Error(errorDetail(payload, "Sign out could not be completed."));
      }
      router.replace("/login");
      router.refresh();
    } catch (error) {
      setLogoutError(
        error instanceof Error ? error.message : "Sign out could not be completed.",
      );
    }
  }

  function submitChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = chatInput.trim();
    if (!text || chatStatus === "submitted" || chatStatus === "streaming") return;
    setChatInput("");
    sendChatMessage(text);
  }

  function sendChatMessage(text: string) {
    followLatestMessage.current = true;
    clearChatError();
    void sendMessage({ text });
  }

  async function showMoreRestaurants() {
    if (restaurantResults.length > visibleRestaurantCount) {
      setVisibleRestaurantCount((count) =>
        Math.min(
          nextVisibleRestaurantCount(count, restaurantTotal),
          restaurantResults.length,
        ),
      );
      return;
    }
    if (restaurantResults.length >= restaurantTotal || restaurantSearchLoading) return;
    if (await searchRestaurants(undefined, true)) {
      setVisibleRestaurantCount((count) =>
        nextVisibleRestaurantCount(count, restaurantTotal),
      );
    }
  }

  function resetVisibleRestaurants() {
    setVisibleRestaurantCount(RESTAURANT_PAGE_SIZE);
    setRestaurantResults([]);
    setRestaurantTotal(0);
    setRestaurantSearchAttempted(false);
    setRestaurantSearchError("");
  }

  function handleChatThreadScroll(event: UIEvent<HTMLDivElement>) {
    const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
    followLatestMessage.current =
      scrollHeight - scrollTop - clientHeight < 72;
  }

  if (profileError) {
    return (
      <main className="dashboard-loading" role="alert">
        <p>{profileError}</p>
        <button className="button button-secondary" onClick={() => router.refresh()}>
          Try again
        </button>
      </main>
    );
  }
  if (!profile) {
    return (
      <main className="dashboard-loading" aria-live="polite">
        <LoaderCircle className="spin" aria-hidden="true" />
        <p>Opening your table…</p>
      </main>
    );
  }

  return (
    <main className="dashboard-shell">
      <BrandNavbar className="dashboard-header">
        <div className="profile-constraints" aria-label="Your saved food profile">
          <span className="profile-location"><MapPin size={14} aria-hidden="true" />{profile.city}</span>
          <span>{profile.diet}</span>
          <span>
            Allergens: {profile.allergens.length
              ? profile.allergens.map((allergen) => allergen.replaceAll("_", " ")).join(", ")
              : "None"}
          </span>
          <span>Budget {profile.budget === null ? "Not provided" : currency(profile.budget)}</span>
        </div>
        <div className="header-status-pills">
          <span className="status-pill">
            <span className="status-indicator status-connected" aria-hidden="true" />
            Session active
          </span>
        </div>
        <button className="icon-button" onClick={() => void logout()} aria-label="Sign out" title="Sign out">
          <LogOut size={17} aria-hidden="true" />
        </button>
      </BrandNavbar>
      {logoutError && <p className="inline-error header-error" role="alert">{logoutError}</p>}

      <section className="dashboard-welcome">
        <div>
          <p className="eyebrow">YOUR FOOD, YOUR WAY</p>
          <h1>What sounds good today?</h1>
          <p className="welcome-note">
            Real restaurants and menus from {profile.city}, filtered for your food preferences.
          </p>
        </div>
      </section>
      {allergenSafety !== false && (
        <div className="safety-banner" role={allergenSafetyError ? "alert" : "status"}>
          <span className="status-dot" aria-hidden="true" />
          {allergenSafety === true
            ? "Food discovery and ordering are paused because an allergen cannot be safely filtered by the catalog."
            : allergenSafetyError || "Verifying your saved allergen safety restrictions…"}
          {allergenSafetyError && (
            <button className="text-button" onClick={() => void refreshAllergenSafety()}>
              Retry
            </button>
          )}
          {allergenSafety === true && (
            <>
              <span>
                Unsupported allergen block:{" "}
                {unsupportedAllergens.length > 0
                  ? unsupportedAllergens.join(", ")
                  : "the saved allergen restriction"}
                .
              </span>
              <button
                className="text-button"
                disabled={allergenClearBusy}
                onClick={() => void clearUnsupportedAllergenBlock()}
              >
                {allergenClearBusy
                  ? "Starting a new chat…"
                  : "Clear block and start a new chat"}
              </button>
            </>
          )}
        </div>
      )}
      {allergenClearStatus && (
        <div className="safety-banner" role="status">
          <span className="status-dot" aria-hidden="true" />
          {allergenClearStatus}
        </div>
      )}

      <div className="dashboard-grid">
        <section className="panel chat-panel" aria-labelledby="assistant-title">
          <div className="panel-heading">
            <div className="panel-icon"><MessageCircle size={18} aria-hidden="true" /></div>
            <div>
              <h2 id="assistant-title">Genie Web Agent</h2>
              <p>Ask for real restaurants, menus or help with your cart.</p>
            </div>
          </div>

          <div
            className="chat-thread"
            ref={chatThreadRef}
            onScroll={handleChatThreadScroll}
            aria-live="polite"
            aria-label="Conversation"
          >
            {messages.length === 0 ? (
              <div className="chat-empty">
                <span className="assistant-avatar"><Bot size={17} aria-hidden="true" /></span>
                <p>Tell me what you’re in the mood for, or ask to see what’s available nearby.</p>
                <div className="suggestion-list">
                  <button onClick={() => sendChatMessage(`Find restaurants in ${profile.city}`)}>
                    Find restaurants
                  </button>
                  <button onClick={() => sendChatMessage("Show me my cart")}>
                    View my cart
                  </button>
                </div>
              </div>
            ) : (
              messages.map((message) => (
                <ChatMessage
                  key={message.id}
                  message={message}
                  profile={profile}
                  cartAllergens={cart?.exclude_allergens ?? []}
                  additionalDiet={additionalDiet}
                  safetyClear={allergenSafety === false}
                  onAdd={addToCart}
                  onLoadMenu={loadMenu}
                  openMenus={openMenus}
                  menuLoading={menuLoading}
                  menuErrors={menuErrors}
                />
              ))
            )}
            {preview && countdown > 0 && (
              <div className="chat-order-actions" aria-label="Pending order preview actions">
                <p>Order preview ready. Confirm only if the details are correct.</p>
                <div>
                  <button
                    className="button button-primary"
                    type="button"
                    disabled={confirmBusy || previewDismissBusy || allergenSafety !== false}
                    onClick={() => void confirmOrder(
                      needsHighValueAck ? "acknowledge_high_value" : "confirm",
                    )}
                  >
                    {needsHighValueAck
                      ? `I acknowledge ${currency(preview.total_amount)}`
                      : "Confirm order"}
                  </button>
                  <button
                    className="button button-secondary"
                    type="button"
                    disabled={confirmBusy || previewDismissBusy}
                    onClick={() => void dismissPreview()}
                  >
                    {previewDismissBusy ? "Dismissing preview…" : "Cancel preview"}
                  </button>
                </div>
              </div>
            )}
            {(chatStatus === "submitted" || chatStatus === "streaming") && (
              <p className="chat-typing" role="status">
                <LoaderCircle size={15} className="spin" aria-hidden="true" />
                {chatStatus === "submitted" ? "Connecting to the menu…" : "Twiggy is thinking…"}
              </p>
            )}
            {chatError && (
              <div className="inline-error" role="alert">
                The assistant could not respond. Please retry.
                <button
                  className="text-button"
                  disabled={chatStatus === "submitted" || chatStatus === "streaming"}
                  onClick={() => void regenerate()}
                >
                  Retry
                </button>
                <button className="text-button" onClick={() => clearChatError()}>Dismiss</button>
              </div>
            )}
          </div>

          <form className="chat-composer" onSubmit={submitChat}>
            <label className="sr-only" htmlFor="chat-message">Message Twiggy Genie</label>
            <textarea
              id="chat-message"
              rows={1}
              value={chatInput}
              onChange={(event) => setChatInput(event.target.value)}
              placeholder="Try “Find a Jain-friendly dinner…”"
              maxLength={4000}
              disabled={chatStatus === "submitted" || chatStatus === "streaming"}
              onKeyDown={(event) => {
                if (
                  event.key === "Enter" &&
                  !event.shiftKey &&
                  !event.nativeEvent.isComposing
                ) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
            />
            <button
              className="send-button"
              type="submit"
              aria-label="Send message"
              disabled={!chatInput.trim() || chatStatus === "submitted" || chatStatus === "streaming"}
            >
              <Send size={17} aria-hidden="true" />
            </button>
          </form>
          <p className="privacy-note">Your allergen restrictions are applied before recommendations.</p>
        </section>

      <section className="panel discovery-panel" aria-labelledby="discovery-title">
        <div className="panel-heading">
          <div className="panel-icon"><Search size={18} aria-hidden="true" /></div>
          <div>
            <h2 id="discovery-title">Find your next favorite</h2>
            <p>Search restaurants, available dishes, and cuisines in {profile.city}.</p>
          </div>
        </div>
        <form
          className="discovery-form"
          onSubmit={(event) => void searchRestaurants(event)}
        >
          <label className="form-field">
            <span>Restaurant name</span>
            <input
              value={restaurantQuery}
              onChange={(event) => {
                setRestaurantQuery(event.target.value);
                resetVisibleRestaurants();
              }}
              maxLength={120}
              placeholder="Search restaurant name"
            />
          </label>
          <label className="form-field">
            <span>Dish name</span>
            <input
              value={dishQuery}
              onChange={(event) => {
                setDishQuery(event.target.value);
                resetVisibleRestaurants();
              }}
              maxLength={120}
              placeholder="Search available dishes"
            />
          </label>
          <label className="form-field">
            <span>Cuisine</span>
            <input
              value={cuisineQuery}
              onChange={(event) => {
                setCuisineQuery(event.target.value);
                resetVisibleRestaurants();
              }}
              maxLength={80}
              placeholder="Any cuisine"
            />
          </label>
          <label className="form-field">
            <span>Additional diet filter</span>
            <select
              value={additionalDiet}
              onChange={(event) => {
                setAdditionalDiet(event.target.value as AdditionalDietaryFilter);
                setOpenMenus({});
                resetVisibleRestaurants();
              }}
            >
              <option value="profile">Use my {profile.diet} profile</option>
              <option value="veg">Vegetarian</option>
              <option value="jain">Jain-friendly</option>
              <option value="eggetarian">Eggetarian</option>
            </select>
          </label>
          <label className="form-field">
            <span>Minimum rating</span>
            <select
              value={minimumRating}
              onChange={(event) => {
                setMinimumRating(event.target.value);
                resetVisibleRestaurants();
              }}
            >
              <option value="">Any rating</option>
              <option value="3">3+ stars</option>
              <option value="4">4+ stars</option>
              <option value="4.5">4.5+ stars</option>
            </select>
          </label>
          <label className="form-field">
            <span>Maximum ETA</span>
            <select
              value={maximumEta}
              onChange={(event) => {
                setMaximumEta(event.target.value);
                resetVisibleRestaurants();
              }}
            >
              <option value="">Any ETA</option>
              <option value="45">45 minutes</option>
              <option value="60">60 minutes</option>
            </select>
          </label>
          <fieldset className="catalog-filter-list">
            <legend>Catalog filters</legend>
            <label className="catalog-filter">
              <input
                type="checkbox"
                checked={vegOnly}
                onChange={(event) => {
                  setVegOnly(event.target.checked);
                  resetVisibleRestaurants();
                }}
              />
              <span>Veg Only</span>
            </label>
            <label className="catalog-filter">
              <input
                type="checkbox"
                checked={under300}
                onChange={(event) => {
                  setUnder300(event.target.checked);
                  resetVisibleRestaurants();
                }}
              />
              <span>Under ₹300</span>
            </label>
            <label className="catalog-filter">
              <input
                type="checkbox"
                checked={under30Minutes}
                onChange={(event) => {
                  setUnder30Minutes(event.target.checked);
                  resetVisibleRestaurants();
                }}
              />
              <span>ETA under 30 min</span>
            </label>
            <label className="catalog-filter">
              <input
                type="checkbox"
                checked={openNow}
                onChange={(event) => {
                  setOpenNow(event.target.checked);
                  resetVisibleRestaurants();
                }}
              />
              <span>Open Now</span>
            </label>
          </fieldset>
          <p className="catalog-filter-help">
            Under ₹300 means at least one currently available dish is priced below ₹300.
          </p>
          <button
            className="button button-primary discovery-submit"
            type="submit"
            disabled={allergenSafety !== false || restaurantSearchLoading}
          >
            {restaurantSearchLoading
              ? <LoaderCircle size={16} className="spin" aria-hidden="true" />
              : <Search size={16} aria-hidden="true" />}
            {restaurantSearchLoading ? "Searching…" : "Search restaurants"}
          </button>
        </form>
        <div className="restriction-list discovery-restrictions" aria-label="Active food restrictions">
          <span>Filtering for:</span>
          {profile.allergens.map((allergen) => (
            <span className="restriction-chip" key={`profile-${allergen}`}>
              {allergen.replaceAll("_", " ")}
            </span>
          ))}
          {(cart?.exclude_allergens ?? [])
            .filter((allergen) => !profile.allergens.includes(allergen))
            .map((allergen) => (
              <span className="restriction-chip" key={`cart-${allergen}`}>
                {allergen.replaceAll("_", " ")}
              </span>
            ))}
          {profile.allergens.length === 0 && !cart?.exclude_allergens.length && (
            <span className="muted">No saved allergen exclusions</span>
          )}
        </div>
        {restaurantSearchError && (
          <p className="inline-error discovery-error" role="alert">
            {restaurantSearchError}
            <button
              className="text-button"
              disabled={restaurantSearchLoading || allergenSafety !== false}
              onClick={() => void searchRestaurants()}
              type="button"
            >
              Retry
            </button>
          </p>
        )}
        {restaurantSearchLoading && (
          <p className="small-loading discovery-feedback" role="status">
            <LoaderCircle className="spin" size={16} aria-hidden="true" />
            Searching matching restaurants…
          </p>
        )}
        {!restaurantSearchLoading && restaurantSearchAttempted &&
          !restaurantSearchError && restaurantResults.length === 0 && (
            <div className="empty-state discovery-empty">
              <Search size={20} aria-hidden="true" />
              <p>No restaurants match these filters.</p>
              <span>Try a broader search or remove a filter.</span>
            </div>
          )}
        {allergenSafety === false && restaurantResults.length > 0 && (
          <div className="discovery-results">
            {visibleCatalogResults(restaurantResults, visibleRestaurantCount).map((restaurant) => (
              <RestaurantCard
                key={restaurant.id}
                restaurant={restaurant}
                profile={profile}
                cartAllergens={cart?.exclude_allergens ?? []}
                additionalDiet={additionalDiet}
                onAdd={(dishId) => addToCart(restaurant.id, dishId)}
                onLoadMenu={loadMenu}
                menu={openMenus[restaurant.id]}
                menuLoading={menuLoading[restaurant.id] ?? false}
                menuError={menuErrors[restaurant.id] ?? ""}
              />
            ))}
          </div>
        )}
        {restaurantResults.length > 0 && (
          <CatalogPagination
            visibleCount={visibleRestaurantCount}
            total={restaurantTotal}
            loading={restaurantSearchLoading}
            onShowMore={() => void showMoreRestaurants()}
            onShowLess={() => setVisibleRestaurantCount(RESTAURANT_PAGE_SIZE)}
          />
        )}
      </section>

        <aside className="dashboard-sidebar">
          <div className="sidebar-tabs" role="tablist" aria-label="Sidebar sections">
            <button
              id="sidebar-cart-tab"
              type="button"
              role="tab"
              aria-selected={activeSidebarTab === "cart"}
              aria-controls="sidebar-cart-panel"
              onClick={() => setActiveSidebarTab("cart")}
            >
              Cart &amp; orders
            </button>
            <button
              id="sidebar-profile-tab"
              type="button"
              role="tab"
              aria-selected={activeSidebarTab === "profile"}
              aria-controls="sidebar-profile-panel"
              onClick={() => setActiveSidebarTab("profile")}
            >
              Profile
            </button>
          </div>
          {activeSidebarTab === "profile" ? (
            <div id="sidebar-profile-panel" role="tabpanel" aria-labelledby="sidebar-profile-tab">
              <ProfileDetails profile={profile} />
            </div>
          ) : (
          <div
            id="sidebar-cart-panel"
            className="side-stack"
            role="tabpanel"
            aria-labelledby="sidebar-cart-tab"
          >
          <section className="panel cart-panel" aria-labelledby="cart-title">
            <div className="panel-heading panel-heading-between">
              <div className="panel-heading">
                <div className="panel-icon"><ShoppingBag size={18} aria-hidden="true" /></div>
                <div>
                  <h2 id="cart-title">Your cart</h2>
                  <p>{cart?.items.length ?? 0} {cart?.items.length === 1 ? "item" : "items"}</p>
                </div>
              </div>
              {cart && (cart.items.length > 0 || cart.exclude_allergens.length > 0) && (
                <button className="text-button" disabled={cartBusy} onClick={() => void clearCart()}>Clear cart &amp; exclusions</button>
              )}
            </div>

            {loadingCart && !cart ? (
              <div className="small-loading"><LoaderCircle className="spin" size={17} aria-hidden="true" /> Loading cart…</div>
            ) : cart?.items.length ? (
              <>
                <ul className="cart-items">
                  {cart.items.map((item) => (
                    <li className="cart-row" key={item.id}>
                      <div className="cart-item-info">
                        <span>{item.dish_name}</span>
                        <small>{currency(item.unit_price)} each</small>
                      </div>
                      <div className="quantity-control" aria-label={`${item.dish_name} quantity`}>
                        <button
                          aria-label={`Decrease ${item.dish_name} quantity`}
                          disabled={item.quantity <= 1 || cartBusy || allergenSafety !== false}
                          onClick={() => void updateQuantity(item.id, item.quantity - 1)}
                        ><Minus size={13} aria-hidden="true" /></button>
                        <span aria-live="polite">{item.quantity}</span>
                        <button
                          aria-label={`Increase ${item.dish_name} quantity`}
                          disabled={item.quantity >= 99 || cartBusy || allergenSafety !== false}
                          onClick={() => void updateQuantity(item.id, item.quantity + 1)}
                        ><Plus size={13} aria-hidden="true" /></button>
                      </div>
                      <strong>{currency(item.line_total)}</strong>
                      <button
                        className="remove-button"
                        aria-label={`Remove ${item.dish_name}`}
                        disabled={cartBusy}
                        onClick={() => void removeCartItem(item.id)}
                      ><X size={15} aria-hidden="true" /></button>
                    </li>
                  ))}
                </ul>
                <div className="cart-total"><span>Subtotal</span><strong>{currency(cart.total)}</strong></div>
                <div className="cart-total cart-fee"><span>Delivery fee</span><span>{currency(cart.delivery_fee)}</span></div>
                <div className="cart-total grand-total"><strong>Total</strong><strong>{currency(cart.total + cart.delivery_fee)}</strong></div>
                <p className="cart-budget">
                  {profile.budget === null
                    ? "Budget cap not provided"
                    : `Budget cap ${currency(profile.budget)} · ${
                        cart.total > profile.budget ? "Over budget" : "Within budget"
                      }`}
                </p>
                {cart.max_total !== null && (
                  <p className="cart-limit">Saved cart limit: {currency(cart.max_total)}</p>
                )}
                <button className="button button-primary preview-button" disabled={cartBusy || allergenSafety !== false} onClick={() => void createPreview()}>
                  Review order <ArrowDown size={15} aria-hidden="true" />
                </button>
              </>
            ) : (
              <div className="empty-state">
                <ShoppingBag size={22} aria-hidden="true" />
                <p>Your cart is empty.</p>
                <span>Add a dish from a restaurant or menu to get started.</span>
              </div>
            )}
            {cart && (
              <>
                <div className="restriction-list" aria-label="Saved allergen exclusions">
                  <span>Saved profile &amp; cart exclusions:</span>
                  {profile.allergens.map((allergen) => (
                    <span className="restriction-chip" key={`profile-${allergen}`}>
                      {allergen.replaceAll("_", " ")}
                    </span>
                  ))}
                  {cart.exclude_allergens
                    .filter((allergen) => !profile.allergens.includes(allergen))
                    .map((allergen) => (
                      <span className="restriction-chip" key={`cart-${allergen}`}>
                        {allergen.replaceAll("_", " ")}
                      </span>
                    ))}
                  {profile.allergens.length === 0 &&
                    cart.exclude_allergens.length === 0 && (
                      <span className="muted">none saved</span>
                    )}
                </div>
                <form className="restriction-form" onSubmit={addRestriction}>
                  <label className="sr-only" htmlFor="add-restriction">Add allergen exclusion</label>
                  <select
                    id="add-restriction"
                    value={allergenChoice}
                    onChange={(event) => setAllergenChoice(event.target.value)}
                    disabled={cartBusy}
                  >
                    <option value="">Add an allergen exclusion</option>
                    {SUPPORTED_ALLERGENS.filter(
                      ([key]) =>
                        !cart.exclude_allergens.includes(key) &&
                        !profile.allergens.includes(key),
                    ).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
                  </select>
                  <button className="button button-secondary button-small" disabled={!allergenChoice || cartBusy} type="submit">
                    Add
                  </button>
                </form>
              </>
            )}
            {cartError && <p className="inline-error" role="alert">{cartError}</p>}
          </section>

          <OrderPreviewCard
            preview={preview}
            countdown={countdown}
            error={previewError}
            previewBusy={previewBusy}
            canPreview={Boolean(cart?.items.length) && allergenSafety === false}
            needsHighValueAck={needsHighValueAck}
            busy={confirmBusy}
            safetyClear={allergenSafety === false}
            budgetCap={profile.budget}
            onConfirm={confirmOrder}
            dismissBusy={previewDismissBusy}
            onDismissPreview={() => void dismissPreview()}
            onPreview={() => void createPreview()}
          />

          <TrackingPanel
            orders={orders}
            error={ordersError || cancelError}
            loading={ordersLoading}
            cancellingOrderId={cancellingOrderId}
            onCancel={cancelOrder}
            onRefresh={() => void refreshOrders()}
          />
          </div>
          )}
        </aside>
      </div>
    </main>
  );
}

type ChatMessageProps = {
  message: UIMessage;
  profile: UserProfile;
  cartAllergens: string[];
  additionalDiet: AdditionalDietaryFilter;
  safetyClear: boolean;
  onAdd: (restaurantId: string, dishId: string) => Promise<void>;
  onLoadMenu: (restaurantId: string) => Promise<void>;
  openMenus: Record<string, MenuDish[]>;
  menuLoading: Record<string, boolean>;
  menuErrors: Record<string, string>;
};

function ChatMessage({
  message,
  profile,
  cartAllergens,
  additionalDiet,
  safetyClear,
  onAdd,
  onLoadMenu,
  openMenus,
  menuLoading,
  menuErrors,
}: ChatMessageProps) {
  const [addError, setAddError] = useState("");
  const isAssistant = message.role === "assistant";
  return (
    <article className={`chat-message ${isAssistant ? "assistant-message" : "user-message"}`}>
      <div className="message-content">
        {message.parts.map((part, index) => {
          if (part.type === "text") {
            return <p key={`${message.id}-text-${index}`}>{part.text}</p>;
          }
          return null;
        })}
        {safetyClear && isAssistant && message.parts.some((part) => {
          const tool = readToolPart(part);
          return Boolean(tool && tool.toolName.includes("search restaurants"));
        }) && (
          <div className="restaurant-results">
            {message.parts.flatMap((part, index) => {
              const tool = readToolPart(part);
              if (!tool || !tool.toolName.includes("search restaurants")) return [];
              const restaurants = parseRestaurantHits(tool.output);
              return restaurants.map((restaurant) => (
                <RestaurantCard
                  key={`${message.id}-${restaurant.id}-${index}`}
                  restaurant={restaurant}
                  profile={profile}
                  cartAllergens={cartAllergens}
                  additionalDiet={additionalDiet}
                  onAdd={async (dishId) => {
                    setAddError("");
                    try {
                      await onAdd(restaurant.id, dishId);
                    } catch (error) {
                      setAddError(error instanceof Error ? error.message : "Could not add this dish.");
                    }
                  }}
                  onLoadMenu={onLoadMenu}
                  menu={openMenus[restaurant.id]}
                  menuLoading={menuLoading[restaurant.id] ?? false}
                  menuError={menuErrors[restaurant.id] ?? ""}
                />
              ));
            })}
          </div>
        )}
        {addError && <p className="inline-error" role="alert">{addError}</p>}
      </div>
    </article>
  );
}

type RestaurantCardProps = {
  restaurant: RestaurantHit;
  profile: UserProfile;
  cartAllergens: string[];
  additionalDiet: AdditionalDietaryFilter;
  onAdd: (dishId: string) => Promise<void>;
  onLoadMenu: (restaurantId: string) => Promise<void>;
  menu?: MenuDish[];
  menuLoading: boolean;
  menuError: string;
};

function RestaurantCard({
  restaurant,
  profile,
  cartAllergens,
  additionalDiet,
  onAdd,
  onLoadMenu,
  menu,
  menuLoading,
  menuError,
}: RestaurantCardProps) {
  const [pendingDish, setPendingDish] = useState("");
  const dishes = restaurant.dishes.filter((dish) =>
    compatibleHit(dish, profile, cartAllergens, additionalDiet),
  );
  const eta = restaurant.estimated_delivery_minutes ??
    (dishes.length ? Math.min(...dishes.map((dish) => dish.eta_minutes)) : null);
  async function addDish(dishId: string) {
    setPendingDish(dishId);
    try {
      await onAdd(dishId);
    } finally {
      setPendingDish("");
    }
  }
  return (
    <article className="restaurant-card">
      <div className="restaurant-card-heading">
        <div>
          <h3>{restaurant.name}</h3>
          <p className="restaurant-meta">
            <MapPin size={13} aria-hidden="true" /> {restaurant.city}
            {restaurant.cuisine && <span> · {restaurant.cuisine}</span>}
          </p>
        </div>
        <div className="rating-pill" aria-label={restaurant.rating === null ? "Rating unavailable" : `Rating ${restaurant.rating.toFixed(1)} out of 5`}>
          <Star size={13} aria-hidden="true" />
          {restaurant.rating === null ? "—" : restaurant.rating.toFixed(1)}
        </div>
      </div>
      <span className={`open-label ${restaurant.is_open ? "open" : "closed"}`}>
        <span className="status-dot" aria-hidden="true" />
        {restaurant.is_open ? "Open now" : "Closed"}
      </span>
      {(eta !== null || restaurant.delivery_fee !== null || restaurant.price_band !== null) && (
        <div className="restaurant-details" aria-label="Restaurant details">
          {eta !== null && <span><Clock3 size={12} aria-hidden="true" /> {eta} min ETA</span>}
          {restaurant.delivery_fee !== null && (
            <span>{restaurant.delivery_fee === 0 ? "Free delivery" : `${currency(restaurant.delivery_fee)} delivery`}</span>
          )}
          {restaurant.price_band !== null && <span>Price band {restaurant.price_band}</span>}
        </div>
      )}
      {dishes.length ? (
        <div className="dish-hits">
          <p className="small-heading">Matching dishes</p>
          {dishes.map((dish) => (
            <div className="dish-hit-row" key={dish.dish_id}>
              <div className="dish-hit-copy">
                <strong>{dish.name}</strong>
                <span>{currency(dish.price)} <span aria-hidden="true">·</span> <Clock3 size={12} aria-hidden="true" /> {dish.eta_minutes} min</span>
                <DietaryTags vegType={dish.veg_type} jainFriendly={dish.jain_friendly} allergens={dish.allergens} />
              </div>
              <button
                className="add-dish-button"
                onClick={() => void addDish(dish.dish_id)}
                disabled={!restaurant.is_open || pendingDish === dish.dish_id}
                aria-label={`Add ${dish.name} to cart`}
              >
                {pendingDish === dish.dish_id ? <LoaderCircle size={15} className="spin" aria-hidden="true" /> : <Plus size={15} aria-hidden="true" />}
              </button>
            </div>
          ))}
        </div>
      ) : (
        <p className="muted small-note">Browse the safe menu below to see available dishes.</p>
      )}
      <button className="menu-toggle" onClick={() => void onLoadMenu(restaurant.id)} disabled={menuLoading}>
        {menuLoading ? <LoaderCircle size={14} className="spin" aria-hidden="true" /> : <Utensils size={14} aria-hidden="true" />}
        {menuLoading ? "Loading menu…" : menu ? "Refresh menu" : "View menu"}
      </button>
      {menuError && <p className="inline-error" role="alert">{menuError}</p>}
      {menu && (
        <div className="menu-list">
          {menu.length === 0 ? (
            <p className="muted small-note">No available dishes match your dietary profile.</p>
          ) : (
            menu.map((dish) => (
              <div className="menu-dish" key={dish.id}>
                <div>
                  <strong>{dish.name}</strong>
                  <span className="menu-details">
                    {dish.category ?? "Menu item"} · {currency(dish.price)} · {dish.eta_minutes} min
                  </span>
                  <DietaryTags vegType={dish.veg_type} jainFriendly={dish.jain_friendly} allergens={dish.allergens} />
                </div>
                <button
                  className="add-dish-button"
                  onClick={() => void addDish(dish.id)}
                  disabled={!restaurant.is_open || !dish.available || pendingDish === dish.id}
                  aria-label={`Add ${dish.name} to cart`}
                >
                  {pendingDish === dish.id ? <LoaderCircle size={15} className="spin" aria-hidden="true" /> : <Plus size={15} aria-hidden="true" />}
                </button>
              </div>
            ))
          )}
        </div>
      )}
    </article>
  );
}

function DietaryTags({
  vegType,
  jainFriendly,
  allergens,
}: {
  vegType: string;
  jainFriendly: boolean;
  allergens: string[];
}) {
  return (
    <div className="dietary-tags">
      <span className={`diet-tag ${vegType === "veg" ? "veg-tag" : ""}`}>
        {vegType === "veg" ? "Vegetarian" : vegType === "egg" ? "Contains egg" : "Non-vegetarian"}
      </span>
      {jainFriendly && <span className="diet-tag jain-tag">Jain-friendly</span>}
      <span className="allergen-note">
        {allergens.length ? `Catalog allergens: ${allergens.join(", ")}` : "No catalog allergens listed"}
      </span>
    </div>
  );
}

function OrderPreviewCard({
  preview,
  countdown,
  error,
  previewBusy,
  canPreview,
  needsHighValueAck,
  busy,
  safetyClear,
  budgetCap,
  onConfirm,
  dismissBusy,
  onDismissPreview,
  onPreview,
}: {
  preview: Preview | null;
  countdown: number;
  error: string;
  previewBusy: boolean;
  canPreview: boolean;
  needsHighValueAck: boolean;
  busy: boolean;
  safetyClear: boolean;
  budgetCap: number | null;
  onConfirm: (action: "confirm" | "acknowledge_high_value") => Promise<void>;
  dismissBusy: boolean;
  onDismissPreview: () => void;
  onPreview: () => void;
}) {
  return (
    <section className="panel preview-panel" aria-labelledby="preview-title">
      <div className="panel-heading">
        <div className="panel-icon"><Check size={18} aria-hidden="true" /></div>
        <div>
          <h2 id="preview-title">Order review</h2>
          <p>Review totals before placing your order.</p>
        </div>
      </div>
      {!preview ? (
        <div className="preview-empty">
          <p>A secure preview is created only when you request it.</p>
          {error && <p className="inline-error" role="alert">{error}</p>}
          <button className="button button-secondary preview-button" disabled={!safetyClear || !canPreview || previewBusy} onClick={onPreview}>
            {previewBusy
              ? <><LoaderCircle size={15} className="spin" aria-hidden="true" /> Creating preview…</>
              : canPreview
                ? <>Create preview <ArrowUp size={15} aria-hidden="true" /></>
                : "Add items to create a preview"}
          </button>
        </div>
      ) : countdown <= 0 ? (
        <div className="preview-empty">
          <p className="expired-note"><Clock3 size={15} aria-hidden="true" /> This preview expired. Create a fresh one to continue.</p>
          {error && <p className="inline-error" role="alert">{error}</p>}
          <button className="button button-secondary preview-button" disabled={!safetyClear || !canPreview || previewBusy} onClick={onPreview}>
            {previewBusy ? "Refreshing preview…" : "Refresh preview"}
          </button>
        </div>
      ) : (
        <>
          <div className="preview-expiry" role="timer" aria-label={`${countdown} seconds remaining`}>
            <Clock3 size={14} aria-hidden="true" />
            Expires in {Math.floor(countdown / 60)}:{String(countdown % 60).padStart(2, "0")}
          </div>
          <ul className="preview-items">
            {preview.items.map((item) => (
              <li key={item.id}><span>{item.quantity} × {item.dish_name}</span><strong>{currency(item.line_total)}</strong></li>
            ))}
          </ul>
          <div className="preview-total-line"><span>Subtotal</span><span>{currency(preview.subtotal)}</span></div>
          <div className="preview-total-line"><span>Delivery fee</span><span>{currency(preview.delivery_fee)}</span></div>
          <div className="preview-total-line grand-total"><strong>Total</strong><strong>{currency(preview.total_amount)}</strong></div>
          <p className="eta-note"><Clock3 size={14} aria-hidden="true" /> Estimated delivery: {preview.delivery_eta_minutes} min</p>
          <p className={preview.over_budget ? "warning-note" : "preview-check"}>
            {budgetCap === null
              ? "Budget cap not provided."
              : `Budget check: subtotal ${currency(preview.subtotal)} against cap ${currency(budgetCap)} — ${
                  preview.over_budget ? "over budget" : "within budget"
                }.`}
          </p>
          <p className="preview-check">Diet and allergen checks passed for this preview.</p>
          <p className="preview-reference-note">
            The confirmation reference is protected in your session and is not displayed here.
          </p>
          {preview.high_value && (
            <p className="warning-note">
              High-value order: {currency(preview.total_amount)}. A separate acknowledgement is required after you confirm this order.
            </p>
          )}
          {error && <p className="inline-error" role="alert">{error}</p>}
          <div className="preview-actions">
            <button
              className="button button-primary preview-button"
              disabled={busy || dismissBusy || !safetyClear}
              onClick={() => void onConfirm(needsHighValueAck ? "acknowledge_high_value" : "confirm")}
            >
              {busy ? <LoaderCircle size={16} className="spin" aria-hidden="true" /> : null}
              {busy
                ? "Processing…"
                : needsHighValueAck
                  ? `I acknowledge ${currency(preview.total_amount)}`
                  : "Confirm order"}
            </button>
            <button
              className="button button-secondary preview-button"
              disabled={busy || dismissBusy}
              onClick={onDismissPreview}
            >
              {dismissBusy ? "Dismissing preview…" : "Cancel preview"}
            </button>
          </div>
          {needsHighValueAck && (
            <p className="privacy-note">This is a separate acknowledgement; your order has not been placed yet.</p>
          )}
        </>
      )}
    </section>
  );
}

function TrackingPanel({
  orders,
  error,
  loading,
  cancellingOrderId,
  onCancel,
  onRefresh,
}: {
  orders: Order[];
  error: string;
  loading: boolean;
  cancellingOrderId: string;
  onCancel: (orderId: string) => Promise<void>;
  onRefresh: () => void;
}) {
  return (
    <section className="panel tracking-panel" aria-labelledby="tracking-title">
      <div className="panel-heading">
        <div className="panel-icon"><Clock3 size={18} aria-hidden="true" /></div>
        <div>
          <h2 id="tracking-title">Order tracking</h2>
          <p>Latest status from your order history.</p>
        </div>
        <button
          className="text-button tracking-refresh"
          type="button"
          disabled={loading}
          onClick={onRefresh}
          aria-label="Refresh order status"
        >
          <RefreshCw size={14} aria-hidden="true" />
          Refresh
        </button>
      </div>
      {error && <p className="inline-error" role="alert">{error}</p>}
      {loading && orders.length === 0 ? (
        <div className="small-loading tracking-empty" role="status">
          <LoaderCircle className="spin" size={16} aria-hidden="true" />
          Loading order status…
        </div>
      ) : orders.length === 0 ? (
        <div className="empty-state tracking-empty">
          <Clock3 size={21} aria-hidden="true" />
          <p>No orders to track yet.</p>
          <span>Placed orders will appear here with their current status.</span>
        </div>
      ) : (
        <div className="order-list">
          {orders.map((order) => (
            <article className="order-card" key={order.id}>
              <div className="order-card-heading">
                <div>
                  <h3>{order.restaurant_name}</h3>
                  <span>Order ID: {order.id}</span>
                  <span>{currency(order.total_amount)} · {order.delivery_eta_minutes} min estimate</span>
                  <span>Placed {formatTimestamp(order.created_at)}</span>
                </div>
                <span className={`order-status ${order.status === "CANCELLED" ? "status-cancelled" : ""}`}>
                  {order.status.replaceAll("_", " ")}
                </span>
              </div>
              <OrderProgress status={order.status} />
              <ul className="order-items">
                {order.items.map((item) => (
                  <li key={item.id}>{item.quantity} × {item.dish_name}</li>
                ))}
              </ul>
              {["PLACED", "ACCEPTED"].includes(order.status) && (
                <button
                  className="cancel-order-button"
                  type="button"
                  disabled={cancellingOrderId === order.id}
                  onClick={() => void onCancel(order.id)}
                >
                  {cancellingOrderId === order.id
                    ? <LoaderCircle size={14} className="spin" aria-hidden="true" />
                    : <Ban size={14} aria-hidden="true" />}
                  {cancellingOrderId === order.id ? "Cancelling…" : "Cancel order"}
                </button>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

function OrderProgress({ status }: { status: Order["status"] }) {
  if (status === "CANCELLED") {
    return <p className="cancelled-progress">This order was cancelled.</p>;
  }
  const activeIndex = ORDER_STEPS.indexOf(status as (typeof ORDER_STEPS)[number]);
  return (
    <ol className="order-progress" aria-label={`Order progress: ${status.replaceAll("_", " ")}`}>
      {ORDER_STEPS.map((step, index) => (
        <li className={index <= activeIndex ? "progress-complete" : ""} key={step}>
          <span aria-hidden="true" />
          <small>{step.replaceAll("_", " ")}</small>
        </li>
      ))}
    </ol>
  );
}
