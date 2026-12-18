import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Camera,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  CreditCard,
  Expand,
  ExternalLink,
  Heart,
  MapPin,
  MessageCircle,
  MessageSquare,
  Mic,
  Minus,
  Navigation,
  Package,
  Phone,
  Plus,
  RefreshCw,
  Scale,
  Search,
  Send,
  ShieldCheck,
  ShoppingBag,
  ShoppingCart,
  SlidersHorizontal,
  Sparkles,
  Square,
  Star,
  Store,
  Truck,
  X,
} from "lucide-react";
import { apiFetch } from "../api";
import { LIVE_POLL_INTERVAL_MS, useLiveFeedPolling } from "../hooks/useLiveFeedPolling";
import {
  CartSummary,
  ComparisonQuoteItem,
  DealerAlert,
  InventoryItem,
  Location,
  MapPayload,
  OrderRecord,
  PartRequest,
  Recommendation,
} from "../types";
import { WavRecorder } from "../utils/audioWav";
import { GoogleMapPanel } from "./GoogleMapPanel";
import { OrderTrackingCard, VerifiedBadge, buildWhatsappLink } from "./PickupQrCode";

interface Props {
  userLocation: Location;
  gpsStatus: "detecting" | "granted" | "manual";
  onRequestGps: () => void;
  onLocationChange: (loc: Location) => void;
  companyName: string;
  contactPhone: string;
  paymentMode?: "demo" | "cashfree_sandbox";
  resumeSessionId: string | null;
  onClearResume: () => void;
  onOrderOrNotificationChange?: () => void;
  cart?: CartSummary | null;
  onRefreshCart?: () => Promise<CartSummary | void>;
  onOpenCart?: () => void;
  onNavigateToOrders?: (orderId?: string | null) => void;
}

function formatCountdown(expiresAt?: string | null, nowMs?: number): { label: string; expired: boolean } {
  if (!expiresAt) return { label: "24h valid", expired: false };
  const target = new Date(expiresAt).getTime();
  if (Number.isNaN(target)) return { label: "Active", expired: false };
  const diff = target - (nowMs ?? Date.now());
  if (diff <= 0) return { label: "Expired", expired: true };
  const totalMin = Math.floor(diff / 60000);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return { label: `${h}h ${m}m left`, expired: false };
}

function stockBadgeMeta(status?: string): { label: string; cls: string; order: number } {
  if (status === "verified_stock_listing") {
    return { label: "Exact Stock Match", cls: "bg-emerald-50 text-emerald-800 border-emerald-200", order: 0 };
  }
  if (status === "similar_item_listed") {
    return { label: "Similar Part Listed", cls: "bg-amber-50 text-amber-800 border-amber-200", order: 1 };
  }
  return { label: "Stock Unconfirmed", cls: "bg-slate-100 text-slate-600 border-slate-200", order: 2 };
}

interface SelectedQuoteItem {
  key: string;
  supplier_id: string;
  supplier_name: string;
  inventory_id?: string | null;
  part_name: string;
  model_number?: string | null;
  manufacturer?: string | null;
  product_details?: string | null;
  quantity: number;
  source: "listed" | "unlisted";
}

interface UnlistedQuoteDraft {
  id: string;
  part_name: string;
  model_number: string;
  product_details: string;
  quantity: number;
  checked: boolean;
}

export const UserWorkspace: React.FC<Props> = ({
  userLocation,
  gpsStatus,
  onRequestGps,
  companyName,
  contactPhone,
  paymentMode = "demo",
  resumeSessionId,
  onClearResume,
  onOrderOrNotificationChange,
  cart,
  onRefreshCart,
  onOpenCart,
  onNavigateToOrders,
}) => {
  const [textQuery, setTextQuery] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [radiusKm, setRadiusKm] = useState<number>(5);
  const [canExpandRadius, setCanExpandRadius] = useState<boolean>(true);
  const [agentText, setAgentText] = useState<string>(
    "Search any car part or spare part (by text, voice, or photo) to match shops within 5 km."
  );
  const [partRequest, setPartRequest] = useState<PartRequest | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [clarifyAnswer, setClarifyAnswer] = useState("");
  const [identifiedPart, setIdentifiedPart] = useState<any>(null);
  const [requiresConfirm, setRequiresConfirm] = useState(false);

  const [nearbyShops, setNearbyShops] = useState<Recommendation[]>([]);
  const [suppliers, setSuppliers] = useState<Recommendation[]>([]);
  const [mapData, setMapData] = useState<MapPayload | null>(null);
  const [selectedSupplierId, setSelectedSupplierId] = useState<string | null>(null);
  const [selectionNonce, setSelectionNonce] = useState(0);
  const [multiSelectedIds, setMultiSelectedIds] = useState<string[]>([]);
  const [selectedListedItems, setSelectedListedItems] = useState<SelectedQuoteItem[]>([]);
  const [unlistedQuoteItems, setUnlistedQuoteItems] = useState<UnlistedQuoteDraft[]>([]);
  const [showMultiQuotePanel, setShowMultiQuotePanel] = useState(false);
  const [multiDraftPartName, setMultiDraftPartName] = useState("");
  const [multiDraftModel, setMultiDraftModel] = useState("");
  const [multiDraftDetails, setMultiDraftDetails] = useState("");
  const [multiDraftQty, setMultiDraftQty] = useState<number>(1);
  const [multiQuoteNote, setMultiQuoteNote] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [initialLoading, setInitialLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  const [shopSort, setShopSort] = useState<"stock_match" | "distance" | "rating">("stock_match");
  const [showAllShops, setShowAllShops] = useState(false);
  const shopCardRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const pendingScrollIdRef = useRef<string | null>(null);

  const [recording, setRecording] = useState(false);
  const wavRecRef = useRef<WavRecorder | null>(null);
  const [ttsAudioSrc, setTtsAudioSrc] = useState<string | null>(null);

  // Ask availability modal (separate WhatsApp + inquiry storage workflow)
  const [askTarget, setAskTarget] = useState<Recommendation | null>(null);
  const [askChannel, setAskChannel] = useState<"auto" | "click_to_chat">("click_to_chat");
  const [askPartName, setAskPartName] = useState("");
  const [askProductDetails, setAskProductDetails] = useState("");
  const [askQuantity, setAskQuantity] = useState<number>(1);
  const [askCustomerName, setAskCustomerName] = useState("");
  const [askCustomerPhone, setAskCustomerPhone] = useState("");
  const [askNote, setAskNote] = useState("");
  const [askDelivery, setAskDelivery] = useState(true);
  const [askResult, setAskResult] = useState<{
    alert: DealerAlert;
    whatsapp_message: string;
    whatsapp_link?: string | null;
    dealer_phone?: string | null;
  } | null>(null);
  const [waLinks, setWaLinks] = useState<Record<string, { link: string; messageId: string; confirmed?: boolean }>>({});

  // Individual Product Selection, Catalog Browser & Direct Checkout
  const [catalogShop, setCatalogShop] = useState<Recommendation | null>(null);
  const [catalogProducts, setCatalogProducts] = useState<InventoryItem[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogSearch, setCatalogSearch] = useState("");
  const [selectedProduct, setSelectedProduct] = useState<{
    item: InventoryItem;
    shop: Recommendation;
    availableStock: number | null;
    available: boolean;
    loadingDetail?: boolean;
  } | null>(null);
  const [productQty, setProductQty] = useState<number>(1);
  const [cartAdding, setCartAdding] = useState(false);
  const [directCheckout, setDirectCheckout] = useState<{
    item: InventoryItem;
    shop: Recommendation;
    quantity: number;
    fulfilment: "pickup" | "courier";
    payment: "full" | "partial" | "cash_on_pickup";
    windowText: string;
    address: string;
    customerName: string;
    customerPhone: string;
    idemKey: string;
  } | null>(null);
  const [createdCheckoutOrders, setCreatedCheckoutOrders] = useState<OrderRecord[]>([]);

  // Chat Drawer
  const [chatSupplier, setChatSupplier] = useState<Recommendation | null>(null);
  const [commStatus, setCommStatus] = useState<any>(null);
  const [chatInput, setChatInput] = useState("");

  // Quotes, Comparison, Filters & Sorting
  const [quotations, setQuotations] = useState<any[]>([]);
  const [manualQuoteFor, setManualQuoteFor] = useState<string | null>(null);
  const [manualQuoteText, setManualQuoteText] = useState("");
  const [comparison, setComparison] = useState<any>(null);
  const [sortBy, setSortBy] = useState<"overall" | "price_asc" | "price_desc" | "distance" | "rating">("overall");
  const [filterCondition, setFilterCondition] = useState<string>("all");
  const [filterVerifiedOnly, setFilterVerifiedOnly] = useState(false);
  const [filterShortlistedOnly, setFilterShortlistedOnly] = useState(false);
  const [hideExpired, setHideExpired] = useState(false);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  // Checkout Modal + Demo Payment Modal + Active Order Tracking
  const [checkoutItem, setCheckoutItem] = useState<ComparisonQuoteItem | null>(null);
  const [checkoutFulfilment, setCheckoutFulfilment] = useState<"pickup" | "courier">("pickup");
  const [checkoutPayment, setCheckoutPayment] = useState<"full" | "partial" | "cash_on_pickup">("full");
  const [checkoutWindow, setCheckoutWindow] = useState("");
  const [checkoutIdemKey, setCheckoutIdemKey] = useState<string>("");
  const [deliveryAddress, setDeliveryAddress] = useState("Plot 5, MIDC Bhosari, Pune");
  const [demoPayOrder, setDemoPayOrder] = useState<OrderRecord | null>(null);
  const [demoPaying, setDemoPaying] = useState(false);
  const [activeOrder, setActiveOrder] = useState<OrderRecord | null>(null);
  const [trackingDetail, setTrackingDetail] = useState<any>(null);
  const orderCardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const returnCheckoutId = params.get("checkout_id");
    const returnOrderId = params.get("order_id");
    if (!returnOrderId && !returnCheckoutId) return;

    let cancelled = false;
    (async () => {
      try {
        if (returnCheckoutId) {
          const verifyRes = await apiFetch<{
            status: string;
            cf_order_status?: string;
            orders?: OrderRecord[];
          }>(`/api/v1/checkout/${encodeURIComponent(returnCheckoutId)}/cashfree/verify-status`, {
            method: "POST",
          });
          if (cancelled) return;
          const ordersList = verifyRes.orders || [];
          if (ordersList.length > 0) {
            setCreatedCheckoutOrders(ordersList);
            setActiveOrder(ordersList[0]);
            const tr = await apiFetch<any>(`/api/v1/orders/${encodeURIComponent(ordersList[0].id)}/tracking`).catch(
              () => null
            );
            if (!cancelled && tr) {
              setTrackingDetail(tr);
              if (tr.order) setActiveOrder(tr.order);
            }
          }
          const label =
            verifyRes.status === "ok" ? "SUCCESS" : verifyRes.status === "failed" ? "FAILED" : "PENDING";
          setNotice(
            `Returned from Cashfree checkout. Verified payment status: ${label}${verifyRes.cf_order_status ? ` (${verifyRes.cf_order_status})` : ""}.`
          );
          onOrderOrNotificationChange?.();
          await onRefreshCart?.();
          window.history.replaceState({}, "", window.location.pathname);
          setTimeout(() => orderCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 100);
          return;
        }

        if (!returnOrderId) return;
        const verifyRes = await apiFetch<{
          status: string;
          cf_order_status?: string;
          order_status?: string;
        }>(`/api/v1/orders/${encodeURIComponent(returnOrderId)}/cashfree/verify-status`, {
          method: "POST",
        });
        const tr = await apiFetch<any>(`/api/v1/orders/${encodeURIComponent(returnOrderId)}/tracking`).catch(() => null);
        if (cancelled) return;
        if (tr) {
          setTrackingDetail(tr);
          if (tr.order) {
            setActiveOrder(tr.order);
            setCreatedCheckoutOrders([tr.order]);
          }
        }
        const label =
          verifyRes.status === "ok"
            ? "SUCCESS"
            : verifyRes.status === "failed"
              ? "FAILED"
              : "PENDING";
        setNotice(
          `Returned from Cashfree checkout. Verified payment status: ${label}${verifyRes.cf_order_status ? ` (${verifyRes.cf_order_status})` : ""}.`
        );
        onOrderOrNotificationChange?.();
        await onRefreshCart?.();
        window.history.replaceState({}, "", window.location.pathname);
        setTimeout(() => orderCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 100);
      } catch (err: any) {
        if (!cancelled) {
          setNotice(err?.message || "Unable to verify Cashfree return status.");
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  // Review Modal
  const [reviewTarget, setReviewTarget] = useState<{ supplierId: string; name: string; orderId?: string } | null>(null);
  const [revRating, setRevRating] = useState(5);
  const [revAccuracy, setRevAccuracy] = useState(5);
  const [revComment, setRevComment] = useState("");

  // Live countdown ticker
  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 30000);
    return () => clearInterval(id);
  }, []);

  // Isolated 5-minute background polling for incoming quotes & active order tracking only
  const pollUserLiveFeeds = React.useCallback(async () => {
    if (!sessionId && !activeOrder?.id) return;
    try {
      const tasks: Promise<void>[] = [];
      if (sessionId) {
        tasks.push(
          apiFetch<{ quotations: any[] }>(`/api/v1/quotations/${sessionId}`)
            .then((res) => {
              if (res?.quotations) setQuotations(res.quotations);
            })
            .catch(() => undefined),
          apiFetch<any>(`/api/v1/communication/${sessionId}/status`)
            .then((st) => {
              if (st) setCommStatus(st);
            })
            .catch(() => undefined)
        );
      }
      if (activeOrder?.id) {
        tasks.push(
          apiFetch<any>(`/api/v1/orders/${activeOrder.id}/tracking`)
            .then((tr) => {
              if (tr) {
                setTrackingDetail(tr);
                if (tr.order) setActiveOrder(tr.order);
              }
            })
            .catch(() => undefined)
        );
      }
      await Promise.all(tasks);
    } catch {
      // ignore transient background poll errors
    }
  }, [sessionId, activeOrder?.id]);

  useLiveFeedPolling(pollUserLiveFeeds, Boolean(sessionId || activeOrder?.id), LIVE_POLL_INTERVAL_MS);

  // Load 5 km nearby shop suggestions automatically when dashboard opens or location changes
  const fetchNearbySuggestions = async (rKm: number = radiusKm) => {
    setInitialLoading(true);
    try {
      const res = await apiFetch<{ suppliers: Recommendation[]; radius_km: number; max_radius_km?: number }>(
        `/api/v1/suppliers/nearby?lat=${userLocation.lat}&lng=${userLocation.lng}&radius_km=${rKm}`
      );
      const list = res.suppliers || [];
      setNearbyShops(list);
      if (!sessionId && suppliers.length === 0) {
        setMapData({
          center: userLocation,
          radius_km: res.radius_km || rKm,
          zoom: rKm <= 6 ? 13 : 12,
          markers: list.map((s, idx) => ({
            id: s.supplier_id,
            supplier_id: s.supplier_id,
            rank: idx + 1,
            title: s.name,
            position: { lat: s.lat, lng: s.lng },
            source: s.source,
            verified_supplier: Boolean(s.verified_supplier || s.verified),
            verification_badge: s.verification_badge,
            phone: s.phone,
            address: s.address,
            distance_m: s.distance_m,
            maps_url: `https://www.google.com/maps/search/?api=1&query=${s.lat},${s.lng}`,
            directions_url: `https://www.google.com/maps/dir/?api=1&destination=${s.lat},${s.lng}`,
            pin_type: "connected_shop",
          })),
        });
      }
    } catch {
      // ignore initial nearby fetch errors if unauthenticated
    } finally {
      setInitialLoading(false);
    }
  };

  useEffect(() => {
    setShowAllShops(false);
    setSelectedSupplierId(null);
    fetchNearbySuggestions(radiusKm);
  }, [userLocation.lat, userLocation.lng]);

  const refreshSession = async (sid: string) => {
    try {
      const snap = await apiFetch<any>(`/api/v1/agent/session/${sid}`);
      setSessionId(sid);
      setPartRequest(snap.session?.part_request || null);
      if (snap.session?.radius_km) setRadiusKm(snap.session.radius_km);
      const sr = (snap.supplier_results || []).map((x: any) => x.payload);
      if (sr.length > 0) {
        setSuppliers(sr);
        setMapData({
          center: { lat: snap.session.lat || userLocation.lat, lng: snap.session.lng || userLocation.lng },
          radius_km: snap.session.radius_km || 5,
          zoom: (snap.session.radius_km || 5) <= 6 ? 13 : 12,
          markers: sr.map((r: Recommendation) => ({
            id: r.supplier_id,
            supplier_id: r.supplier_id,
            rank: r.rank,
            title: r.name,
            position: { lat: r.lat, lng: r.lng },
            source: r.source,
            inventory_status: r.inventory_status,
            verified_supplier: r.verified_supplier,
            verification_badge: r.verification_badge,
            phone: r.phone,
            address: r.address,
            distance_m: r.distance_m,
            travel_time_s: r.travel_time_s,
            maps_url: r.maps_url,
            directions_url: r.directions_url,
            pin_type:
              r.inventory_status === "verified_stock_listing"
                ? "verified_stock"
                : r.inventory_status === "similar_item_listed"
                  ? "similar_stock"
                  : "maps_listing",
          })),
        });
      }
      const qList = snap.quotations || [];
      setQuotations(qList);
      if (qList.length > 0) {
        const cmp = await apiFetch<any>("/api/v1/comparison/generate", {
          method: "POST",
          body: JSON.stringify({ session_id: sid }),
        }).catch(() => null);
        if (cmp) setComparison(cmp);
      } else if (snap.comparison) {
        setComparison(snap.comparison.result);
      }
      if (snap.orders?.length) {
        const latest = snap.orders[snap.orders.length - 1];
        setActiveOrder(latest);
        const tr = await apiFetch<any>(`/api/v1/orders/${latest.id}/tracking`).catch(() => null);
        if (tr) setTrackingDetail(tr);
      }
      const st = await apiFetch<any>(`/api/v1/communication/${sid}/status`);
      setCommStatus(st);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    if (resumeSessionId) {
      refreshSession(resumeSessionId);
      onClearResume();
    }
  }, [resumeSessionId]);

  const applyAgentResponse = async (res: any) => {
    setSessionId(res.session_id);
    setAgentText(res.text || res.agent?.text || "");
    const d = res.data || res.agent?.data || {};
    if (d.part_request) setPartRequest(d.part_request);
    setMissing(d.missing || []);
    setWarnings(d.warnings || []);
    if (typeof d.radius_km === "number") setRadiusKm(d.radius_km);
    setCanExpandRadius(Boolean(d.can_expand_radius ?? ((d.radius_km || 5) < 10)));
    if (d.identified_part) {
      setIdentifiedPart(d.identified_part);
      setRequiresConfirm(Boolean(d.requires_confirmation));
    } else {
      setRequiresConfirm(false);
    }
    if (d.suppliers) {
      setSuppliers(d.suppliers);
      setMultiSelectedIds([]);
      setSelectedSupplierId(null);
      setShowAllShops(false);
    }
    if (d.map) setMapData(d.map);
    setQuotations([]);
    setComparison(null);
    if (res.session_id) {
      const st = await apiFetch<any>(`/api/v1/communication/${res.session_id}/status`).catch(() => null);
      if (st) setCommStatus(st);
    }
  };

  // Fresh search always starts a clean search session so prior searches never pollute new part queries
  const sendTextSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!textQuery.trim()) return;
    setLoading(true);
    setNotice(null);
    setRadiusKm(5);
    setCreatedCheckoutOrders([]);
    setActiveOrder(null);
    setTrackingDetail(null);
    try {
      const res = await apiFetch<any>("/api/v1/input/text", {
        method: "POST",
        body: JSON.stringify({ text: textQuery.trim(), session_id: null, location: userLocation }),
      });
      await applyAgentResponse(res);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const expandSearchTo10Km = async () => {
    setLoading(true);
    setNotice(null);
    setRadiusKm(10);
    setCanExpandRadius(false);
    try {
      if (sessionId) {
        const res = await apiFetch<any>("/api/v1/suppliers/search", {
          method: "POST",
          body: JSON.stringify({ session_id: sessionId, radius_km: 10 }),
        });
        await applyAgentResponse(res);
      } else {
        await fetchNearbySuggestions(10);
      }
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleImageUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setLoading(true);
    setNotice(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("lat", String(userLocation.lat));
      fd.append("lng", String(userLocation.lng));
      if (textQuery.trim()) fd.append("hint", textQuery.trim());
      const res = await apiFetch<any>("/api/v1/input/image", { method: "POST", body: fd });
      await applyAgentResponse(res);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
      e.target.value = "";
    }
  };

  const toggleVoice = async () => {
    if (recording) {
      setRecording(false);
      setLoading(true);
      try {
        const wavBlob = await wavRecRef.current?.stop();
        if (!wavBlob || wavBlob.size < 1000) {
          setNotice("Recording too short — please speak for at least 1 second.");
          return;
        }
        const fd = new FormData();
        fd.append("file", wavBlob, "voice.wav");
        fd.append("lat", String(userLocation.lat));
        fd.append("lng", String(userLocation.lng));
        const res = await apiFetch<any>("/api/v1/voice/converse", { method: "POST", body: fd });
        await applyAgentResponse(res);
        if (res.tts?.audio_base64) {
          setTtsAudioSrc(`data:${res.tts.mime || "audio/wav"};base64,${res.tts.audio_base64}`);
        }
        if (res.transcription?.transcript) {
          setNotice(`Heard: "${res.transcription.transcript}"`);
        }
      } catch (err: any) {
        setNotice(err?.message || "Voice search failed — please type your part name.");
      } finally {
        setLoading(false);
      }
      return;
    }
    try {
      const rec = new WavRecorder();
      await rec.start();
      wavRecRef.current = rec;
      setRecording(true);
    } catch {
      setNotice("Microphone permission denied or unavailable.");
    }
  };

  const sendClarification = async (confirmId?: boolean) => {
    if (!sessionId) return;
    setLoading(true);
    try {
      const res = await apiFetch<any>("/api/v1/agent/clarify", {
        method: "POST",
        body: JSON.stringify({
          session_id: sessionId,
          answer_text: clarifyAnswer.trim() || undefined,
          confirm_identification: confirmId,
          location: userLocation,
        }),
      });
      setClarifyAnswer("");
      await applyAgentResponse(res);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  // Ensure a session exists if user interacts directly with a nearby shop suggestion before typing a query
  const ensureActiveSession = async (): Promise<string> => {
    if (sessionId) return sessionId;
    const res = await apiFetch<any>("/api/v1/input/text", {
      method: "POST",
      body: JSON.stringify({
        text: textQuery.trim() || "Car spare parts",
        location: userLocation,
      }),
    });
    setSessionId(res.session_id);
    if (res.data?.part_request) setPartRequest(res.data.part_request);
    return res.session_id;
  };

  const callShop = async (sup: Recommendation) => {
    try {
      const sidParam = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
      const res = await apiFetch<any>(`/api/v1/suppliers/${sup.supplier_id}/contact${sidParam}`);
      if (!res.tel_url) {
        setNotice(`Phone number not available for ${sup.name}. Try WhatsApp or Ask Availability.`);
        return;
      }
      setNotice(`Calling ${res.name}: ${res.phone} (${res.phone_source === "google" ? "via Google Places" : "verified shop number"})`);
      window.open(res.tel_url, "_self");
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const openWhatsAppShop = async (sup: Recommendation) => {
    const prefill = `Hi ${sup.name}, I found your shop on Purzaping. Do you have ${partRequest?.part_name || textQuery || "car parts"} in stock?`;
    const direct = buildWhatsappLink(sup.phone, prefill);
    if (direct) {
      window.open(direct, "_blank", "noopener,noreferrer");
      return;
    }
    try {
      const sidParam = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
      const res = await apiFetch<any>(`/api/v1/suppliers/${sup.supplier_id}/contact${sidParam}`);
      const link = buildWhatsappLink(res.phone, prefill) || res.whatsapp_link;
      if (link) {
        window.open(link, "_blank", "noopener,noreferrer");
      } else {
        setNotice(`WhatsApp number unavailable for ${sup.name}.`);
      }
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const openAskAvailabilityModal = (shop: Recommendation, item?: InventoryItem | null) => {
    const defaultPart =
      item?.part_name || partRequest?.part_name || textQuery.trim() || "Automobile Spare Part";
    const detailsParts = [
      item?.model_number || partRequest?.model_number,
      item?.manufacturer || partRequest?.manufacturer,
      item?.condition ? `Condition: ${item.condition}` : null,
      item?.description || null,
    ].filter(Boolean);
    setAskTarget(shop);
    setAskPartName(defaultPart);
    setAskProductDetails(detailsParts.join(" · "));
    setAskQuantity(Math.max(1, Number(partRequest?.quantity || 1)));
    setAskCustomerName(companyName || "");
    setAskCustomerPhone(contactPhone || "");
    setAskNote("");
    setAskResult(null);
  };

  const confirmAskShop = async () => {
    if (!askTarget) return;
    if (!askPartName.trim()) {
      setNotice("Please enter the product or spare part name for your availability inquiry.");
      return;
    }
    setLoading(true);
    setNotice(null);
    try {
      const sid = sessionId || undefined;
      const res = await apiFetch<{
        status: string;
        supplier: any;
        alert: DealerAlert;
        message: any;
        whatsapp_message: string;
        whatsapp_link?: string | null;
        dealer_phone?: string | null;
      }>("/api/v1/communication/ask-shop", {
        method: "POST",
        body: JSON.stringify({
          session_id: sid,
          supplier_id: askTarget.supplier_id || askTarget.id,
          mode: askChannel,
          company_name: askCustomerName.trim() || companyName || "Buyer Company",
          contact_phone: askCustomerPhone.trim() || contactPhone || undefined,
          part_name: askPartName.trim(),
          product_details: askProductDetails.trim() || undefined,
          quantity: Math.max(1, Number(askQuantity || 1)),
          ask_courier: askDelivery,
          note: askNote.trim() || undefined,
        }),
      });
      if (res.whatsapp_link && res.message?.id) {
        setWaLinks((prev) => ({
          ...prev,
          [askTarget.supplier_id || askTarget.id || ""]: {
            link: res.whatsapp_link!,
            messageId: res.message.id,
          },
        }));
      }
      setAskResult({
        alert: res.alert,
        whatsapp_message: res.whatsapp_message,
        whatsapp_link: res.whatsapp_link,
        dealer_phone: res.dealer_phone,
      });
      setNotice(
        `Availability inquiry saved for ${askTarget.name} and added to dealer Quote Requests.`
      );
      if (sid) await refreshSession(sid);
      onOrderOrNotificationChange?.();
    } catch (err: any) {
      setNotice(err.message || "Could not submit availability inquiry.");
    } finally {
      setLoading(false);
    }
  };

  const openShopCatalog = async (shop: Recommendation) => {
    const sid = shop.supplier_id || shop.id;
    if (!sid) return;
    setCatalogShop(shop);
    setCatalogProducts(shop.inventory || []);
    setCatalogSearch("");
    setCatalogLoading(true);
    try {
      const res = await apiFetch<{ supplier: any; products: InventoryItem[] }>(
        `/api/v1/suppliers/${encodeURIComponent(sid)}/products`
      );
      setCatalogProducts(res.products || []);
      if (res.supplier) {
        setCatalogShop((prev) => (prev ? { ...prev, ...res.supplier } : shop));
      }
    } catch (err: any) {
      setNotice(err.message || "Failed to load shop catalog.");
    } finally {
      setCatalogLoading(false);
    }
  };

  const openProductDetail = async (shop: Recommendation, item: InventoryItem) => {
    const invId = item.inventory_id || item.id;
    const stock = item.quantity != null ? Number(item.quantity) : null;
    const available = item.available ?? (stock === null ? true : stock > 0);
    setProductQty(1);
    setSelectedProduct({
      item,
      shop,
      availableStock: stock,
      available,
      loadingDetail: Boolean(invId),
    });
    if (!invId) return;
    try {
      const res = await apiFetch<{
        product: InventoryItem & { available_stock?: number | null; available?: boolean };
        dealer: any;
      }>(`/api/v1/products/${encodeURIComponent(invId)}`);
      setSelectedProduct((prev) => {
        if (!prev) return prev;
        const freshItem = res.product || prev.item;
        const freshDealer = res.dealer ? { ...prev.shop, ...res.dealer } : prev.shop;
        const freshStock =
          freshItem.available_stock != null
            ? Number(freshItem.available_stock)
            : freshItem.quantity != null
              ? Number(freshItem.quantity)
              : prev.availableStock;
        return {
          item: freshItem,
          shop: freshDealer,
          availableStock: freshStock,
          available: freshItem.available ?? (freshStock === null ? true : freshStock > 0),
          loadingDetail: false,
        };
      });
    } catch {
      setSelectedProduct((prev) => (prev ? { ...prev, loadingDetail: false } : null));
    }
  };

  const handleAddToCart = async (shop: Recommendation, item: InventoryItem, qty: number = 1) => {
    const invId = item.inventory_id || item.id;
    if (!invId) {
      setNotice("This item is an external listing without live stock. Use Ask Availability instead.");
      return;
    }
    if (item.unit_price == null || Number(item.unit_price) <= 0) {
      openAskAvailabilityModal(shop, item);
      return;
    }
    setCartAdding(true);
    setNotice(null);
    try {
      await apiFetch("/api/v1/cart/items", {
        method: "POST",
        body: JSON.stringify({ inventory_id: invId, quantity: Math.max(1, qty) }),
      });
      await onRefreshCart?.();
      setNotice(`Added ${qty} x ${item.part_name} to cart.`);
    } catch (err: any) {
      setNotice(err.message || "Could not add item to cart.");
    } finally {
      setCartAdding(false);
    }
  };

  const openDirectCheckout = (shop: Recommendation, item: InventoryItem, qty: number = 1) => {
    const invId = item.inventory_id || item.id;
    if (!invId || item.unit_price == null || Number(item.unit_price) <= 0) {
      openAskAvailabilityModal(shop, item);
      return;
    }
    const maxStock = item.quantity != null ? Number(item.quantity) : null;
    if (maxStock !== null && maxStock <= 0) {
      setNotice(`${item.part_name} is out of stock. Use Ask Availability to request restock.`);
      return;
    }
    const clampedQty = maxStock !== null ? Math.max(1, Math.min(qty, maxStock)) : Math.max(1, qty);
    const rand =
      typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID().slice(0, 8) : `${Date.now()}`;
    setDirectCheckout({
      item,
      shop,
      quantity: clampedQty,
      fulfilment: "pickup",
      payment: shop.accepts_cash_on_pickup ? "cash_on_pickup" : "full",
      windowText: shop.pickup_window_text || "Mon–Sat, 9:30 AM – 7:00 PM",
      address: deliveryAddress,
      customerName: companyName || "",
      customerPhone: contactPhone || "",
      idemKey: `buy-${invId.slice(0, 8)}-${clampedQty}-${rand}`,
    });
    setSelectedProduct(null);
  };

  const submitDirectPurchase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!directCheckout || loading) return;
    const invId = directCheckout.item.inventory_id || directCheckout.item.id;
    if (!invId) return;
    setLoading(true);
    setNotice(null);
    try {
      const res = await apiFetch<{
        status: string;
        orders: OrderRecord[];
        order: OrderRecord;
        checkout_id?: string | null;
        total_payable_now: number;
      }>("/api/v1/orders/purchase", {
        method: "POST",
        body: JSON.stringify({
          source: "buy_now",
          items: [{ inventory_id: invId, quantity: directCheckout.quantity }],
          fulfilment_type: directCheckout.fulfilment,
          payment_option: directCheckout.payment,
          pickup_window: directCheckout.fulfilment === "pickup" ? directCheckout.windowText : undefined,
          delivery_address: directCheckout.fulfilment === "courier" ? directCheckout.address : undefined,
          customer_name: directCheckout.customerName.trim() || undefined,
          customer_phone: directCheckout.customerPhone.trim() || undefined,
          idempotency_key: directCheckout.idemKey,
        }),
      });
      const order = res.order;
      setCreatedCheckoutOrders(res.orders || [order]);
      setActiveOrder(order);
      setDirectCheckout(null);
      if (directCheckout.payment === "cash_on_pickup") {
        setNotice(`Pickup order ${order.order_code || order.id.slice(0, 8)} confirmed (Cash on Pickup).`);
      } else if (paymentMode === "demo") {
        setDemoPayOrder(order);
      } else {
        setNotice(
          `Order ${order.order_code || order.id.slice(0, 8)} created (Status: PENDING). Click "Pay Now" below to pay via Cashfree Sandbox.`
        );
        setTimeout(() => orderCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 100);
      }
      const tr = await apiFetch<any>(`/api/v1/orders/${order.id}/tracking`).catch(() => null);
      if (tr) {
        setTrackingDetail(tr);
        if (tr.order) setActiveOrder(tr.order);
      }
      onOrderOrNotificationChange?.();
    } catch (err: any) {
      setNotice(err.message || "Could not place order.");
    } finally {
      setLoading(false);
    }
  };

  const toggleListedItemForQuote = (shop: Recommendation, inv: InventoryItem, fallbackIdx: number = 0) => {
    const sid = shop.supplier_id || shop.id || "";
    if (!sid) return;
    const itemKey = `${sid}::${inv.inventory_id || inv.id || `${inv.part_name}::${fallbackIdx}`}`;
    setSelectedListedItems((prev) => {
      const exists = prev.some((x) => x.key === itemKey);
      if (exists) return prev.filter((x) => x.key !== itemKey);
      const details = [inv.condition ? `Condition: ${inv.condition}` : null, inv.description || null]
        .filter(Boolean)
        .join(" · ");
      return [
        ...prev,
        {
          key: itemKey,
          supplier_id: sid,
          supplier_name: shop.name,
          inventory_id: inv.inventory_id || inv.id || null,
          part_name: inv.part_name,
          model_number: inv.model_number || null,
          manufacturer: inv.manufacturer || null,
          product_details: details || null,
          quantity: 1,
          source: "listed",
        },
      ];
    });
  };

  const addUnlistedQuotePart = (e?: React.FormEvent) => {
    e?.preventDefault();
    const name = multiDraftPartName.trim();
    if (!name) {
      setNotice("Enter a spare part name to add it to your multi-part quote list.");
      return;
    }
    const draftId = `unlisted-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setUnlistedQuoteItems((prev) => [
      ...prev,
      {
        id: draftId,
        part_name: name,
        model_number: multiDraftModel.trim(),
        product_details: multiDraftDetails.trim(),
        quantity: Math.max(1, Number(multiDraftQty) || 1),
        checked: true,
      },
    ]);
    setMultiDraftPartName("");
    setMultiDraftModel("");
    setMultiDraftDetails("");
    setMultiDraftQty(1);
    setNotice(null);
  };

  const requestQuotesMultiShop = async () => {
    const checkedUnlisted = unlistedQuoteItems.filter((x) => x.checked);
    const hasBundledItems = selectedListedItems.length > 0 || checkedUnlisted.length > 0;
    if (!hasBundledItems && multiSelectedIds.length === 0) return;

    if (hasBundledItems) {
      const bundles = new Map<string, any[]>();
      for (const it of selectedListedItems) {
        const list = bundles.get(it.supplier_id) || [];
        list.push({
          inventory_id: it.inventory_id || undefined,
          part_name: it.part_name,
          model_number: it.model_number || undefined,
          manufacturer: it.manufacturer || undefined,
          product_details: it.product_details || undefined,
          quantity: Math.max(1, it.quantity || 1),
          source: "listed",
        });
        bundles.set(it.supplier_id, list);
      }

      if (checkedUnlisted.length > 0) {
        const targetShops =
          multiSelectedIds.length > 0
            ? multiSelectedIds
            : Array.from(bundles.keys());
        if (targetShops.length === 0) {
          setShowMultiQuotePanel(true);
          setNotice("Check at least one recommended shop card below to send your selected unlisted part(s).");
          return;
        }
        for (const sid of targetShops) {
          const list = bundles.get(sid) || [];
          for (const u of checkedUnlisted) {
            list.push({
              part_name: u.part_name,
              model_number: u.model_number || undefined,
              product_details: u.product_details || undefined,
              quantity: Math.max(1, u.quantity || 1),
              source: "unlisted",
            });
          }
          bundles.set(sid, list);
        }
      }

      setLoading(true);
      setNotice(null);
      try {
        const res = await apiFetch<{
          status: string;
          session_id?: string;
          requests?: Array<{
            supplier?: { id: string; name: string };
            message?: { id: string };
            whatsapp_link?: string | null;
            item_count?: number;
          }>;
        }>("/api/v1/communication/quote-requests/batch", {
          method: "POST",
          body: JSON.stringify({
            session_id: sessionId || undefined,
            mode: "auto",
            company_name: companyName || "Buyer Company",
            contact_phone: contactPhone || undefined,
            ask_courier: true,
            note: multiQuoteNote.trim() || undefined,
            requests: Array.from(bundles.entries()).map(([supplier_id, items]) => ({
              supplier_id,
              items,
            })),
          }),
        });
        const links: Record<string, { link: string; messageId: string }> = {};
        for (const r of res.requests || []) {
          if (r.whatsapp_link && r.supplier?.id && r.message?.id) {
            links[r.supplier.id] = { link: r.whatsapp_link, messageId: r.message.id };
          }
        }
        if (Object.keys(links).length > 0) {
          setWaLinks((prev) => ({ ...prev, ...links }));
        }
        const totalBundledItems = Array.from(bundles.values()).reduce((acc, arr) => acc + arr.length, 0);
        setMultiSelectedIds([]);
        setSelectedListedItems([]);
        setUnlistedQuoteItems((prev) => prev.filter((x) => !x.checked));
        setMultiQuoteNote("");
        if (!sessionId && res.session_id) setSessionId(res.session_id);
        setNotice(
          `Combined quote request sent to ${res.requests?.length || bundles.size} shop(s) (${totalBundledItems} item${totalBundledItems === 1 ? "" : "s"}). Track replies in Orders → Availability Inquiries.`
        );
        if (res.session_id || sessionId) {
          await refreshSession(res.session_id || sessionId!);
        }
        onOrderOrNotificationChange?.();
      } catch (err: any) {
        setNotice(err.message || "Could not send combined quote requests.");
      } finally {
        setLoading(false);
      }
      return;
    }

    setLoading(true);
    setNotice(null);
    try {
      const sid = await ensureActiveSession();
      await apiFetch("/api/v1/communication/select", {
        method: "POST",
        body: JSON.stringify({ session_id: sid, supplier_ids: multiSelectedIds }),
      });
      const res = await apiFetch<any>("/api/v1/communication/send", {
        method: "POST",
        body: JSON.stringify({
          session_id: sid,
          mode: "auto",
          company_name: companyName || "Buyer Company",
          contact_phone: contactPhone || undefined,
          ask_courier: true,
        }),
      });
      const links: Record<string, { link: string; messageId: string }> = {};
      for (const m of res.messages || []) {
        if (m.whatsapp_link && m.supplier_id) {
          links[m.supplier_id] = { link: m.whatsapp_link, messageId: m.message_id };
        }
      }
      if (Object.keys(links).length > 0) {
        setWaLinks((prev) => ({ ...prev, ...links }));
      }
      setMultiSelectedIds([]);
      setNotice(`Quote requests sent to ${res.messages?.length || 0} shop(s).`);
      await refreshSession(sid);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const confirmClickToChatSent = async (supplierId: string) => {
    const entry = waLinks[supplierId];
    if (!entry) return;
    await apiFetch(`/api/v1/communication/messages/${entry.messageId}/confirm-sent`, { method: "POST" });
    setWaLinks((prev) => ({ ...prev, [supplierId]: { ...entry, confirmed: true } }));
    if (sessionId) await refreshSession(sessionId);
  };

  const sendChat = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatSupplier || !chatInput.trim()) return;
    try {
      const sid = await ensureActiveSession();
      await apiFetch("/api/v1/communication/chat", {
        method: "POST",
        body: JSON.stringify({
          session_id: sid,
          supplier_id: chatSupplier.supplier_id,
          message: chatInput,
        }),
      });
      setChatInput("");
      await refreshSession(sid);
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const submitManualQuote = async (selectedSupplierId: string) => {
    if (!sessionId || !manualQuoteText.trim()) return;
    setLoading(true);
    try {
      await apiFetch("/api/v1/quotations", {
        method: "POST",
        body: JSON.stringify({
          session_id: sessionId,
          selected_supplier_id: selectedSupplierId,
          raw_message: manualQuoteText,
        }),
      });
      setManualQuoteFor(null);
      setManualQuoteText("");
      await refreshSession(sessionId);
      onOrderOrNotificationChange?.();
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const runComparison = async () => {
    if (!sessionId) return;
    setLoading(true);
    try {
      const res = await apiFetch<any>("/api/v1/comparison/generate", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId }),
      });
      setComparison(res);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const toggleFavoriteQuote = async (quotationId: string, currentFav: boolean) => {
    await apiFetch(`/api/v1/quotations/${quotationId}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorite: !currentFav }),
    });
    if (sessionId) await refreshSession(sessionId);
  };

  const openCheckout = (item: ComparisonQuoteItem, mode: "pickup" | "courier") => {
    setCheckoutItem(item);
    setCheckoutFulfilment(mode);
    setCheckoutWindow(item.pickup_window || "Mon–Sat, 9:30 AM – 7:00 PM");
    setCheckoutPayment(mode === "pickup" && item.accepts_cash_on_pickup ? "cash_on_pickup" : "full");
    const rand = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID().slice(0, 8) : `${Date.now()}`;
    setCheckoutIdemKey(`ord-${(sessionId || "s").slice(0, 8)}-${item.quotation_id.slice(0, 8)}-${rand}`);
  };

  const submitCheckoutOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!checkoutItem || !sessionId || loading) return;
    setLoading(true);
    setNotice(null);
    try {
      const ordRes = await apiFetch<{ order: OrderRecord; idempotent_replay?: boolean }>("/api/v1/orders", {
        method: "POST",
        body: JSON.stringify({
          session_id: sessionId,
          quotation_id: checkoutItem.quotation_id,
          fulfilment_type: checkoutFulfilment,
          payment_option: checkoutPayment,
          pickup_window: checkoutFulfilment === "pickup" ? checkoutWindow : undefined,
          delivery_address: checkoutFulfilment === "courier" ? deliveryAddress : undefined,
          idempotency_key:
            checkoutIdemKey || `ord-${sessionId.slice(0, 8)}-${checkoutItem.quotation_id.slice(0, 8)}-${Date.now()}`,
          mode: "auto",
        }),
      });
      const order = ordRes.order;
      setActiveOrder(order);
      setCheckoutItem(null);

      if (checkoutPayment === "cash_on_pickup") {
        setNotice(`Pickup order ${order.order_code || order.id.slice(0, 8)} confirmed (Cash on Pickup).`);
      } else if (paymentMode === "demo") {
        setDemoPayOrder(order);
      } else {
        setNotice(
          `Order ${order.order_code || order.id.slice(0, 8)} placed (Status: PENDING). Click "Pay Now" below to pay via Cashfree Sandbox.`
        );
        setTimeout(() => orderCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 100);
      }

      const tr = await apiFetch<any>(`/api/v1/orders/${order.id}/tracking`).catch(() => null);
      if (tr) {
        setTrackingDetail(tr);
        if (tr.order) setActiveOrder(tr.order);
      }
      await refreshSession(sessionId);
      onOrderOrNotificationChange?.();
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleDemoPaySuccess = async () => {
    if (!demoPayOrder) return;
    setDemoPaying(true);
    setNotice(null);
    try {
      const res = await apiFetch<{ order?: OrderRecord }>(`/api/v1/orders/${demoPayOrder.id}/demo-pay`, {
        method: "POST",
      });
      if (res.order) setActiveOrder(res.order);
      setDemoPayOrder(null);
      setNotice(`Demo payment confirmed for order ${demoPayOrder.order_code || demoPayOrder.id.slice(0, 8)} (no real money charged).`);
      const tr = await apiFetch<any>(`/api/v1/orders/${demoPayOrder.id}/tracking`).catch(() => null);
      if (tr) {
        setTrackingDetail(tr);
        if (tr.order) setActiveOrder(tr.order);
      }
      if (sessionId) await refreshSession(sessionId);
      onOrderOrNotificationChange?.();
    } catch (err: any) {
      setNotice(err.message || "Demo payment failed.");
    } finally {
      setDemoPaying(false);
    }
  };

  const handleDemoPayFail = async () => {
    if (!demoPayOrder) return;
    const code = demoPayOrder.order_code || demoPayOrder.id.slice(0, 8);
    setDemoPayOrder(null);
    setNotice(`Demo payment failed (simulated) for order ${code}. Order remains unpaid — you can retry anytime.`);
    if (sessionId) await refreshSession(sessionId);
  };

  const submitReview = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewTarget) return;
    await apiFetch("/api/v1/reviews", {
      method: "POST",
      body: JSON.stringify({
        supplier_id: reviewTarget.supplierId,
        order_id: reviewTarget.orderId,
        session_id: sessionId,
        rating: revRating,
        stock_accuracy: revAccuracy,
        comment: revComment || undefined,
      }),
    });
    setReviewTarget(null);
    setRevComment("");
    setNotice("Review submitted!");
  };

  const rawShops = suppliers.length > 0 ? suppliers : nearbyShops;

  const sortedShops = useMemo(() => {
    const list = [...rawShops];
    list.sort((a, b) => {
      if (shopSort === "distance") {
        return (a.distance_m ?? 1e12) - (b.distance_m ?? 1e12);
      }
      if (shopSort === "rating") {
        const ra = a.rating ?? -1;
        const rb = b.rating ?? -1;
        if (rb !== ra) return rb - ra;
        return (a.distance_m ?? 1e12) - (b.distance_m ?? 1e12);
      }
      const oa = stockBadgeMeta(a.inventory_status).order;
      const ob = stockBadgeMeta(b.inventory_status).order;
      if (oa !== ob) return oa - ob;
      if ((a.rank ?? 9999) !== (b.rank ?? 9999)) return (a.rank ?? 9999) - (b.rank ?? 9999);
      return (a.distance_m ?? 1e12) - (b.distance_m ?? 1e12);
    });
    return list;
  }, [rawShops, shopSort]);

  const visibleShops = showAllShops ? sortedShops : sortedShops.slice(0, 10);
  const verifiedCount = useMemo(
    () => sortedShops.filter((s) => Boolean(s.verified_supplier || s.verified)).length,
    [sortedShops]
  );

  // Scroll list to card when selected from map pin
  const handleSelectFromMap = (sid: string) => {
    pendingScrollIdRef.current = sid;
    setSelectedSupplierId(sid);
    const idx = sortedShops.findIndex((x) => (x.supplier_id || x.id) === sid);
    if (idx >= 10 && !showAllShops) {
      setShowAllShops(true);
    }
  };

  useEffect(() => {
    const sid = pendingScrollIdRef.current;
    if (!sid || selectedSupplierId !== sid) return;
    const el = shopCardRefs.current[sid];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
      pendingScrollIdRef.current = null;
    }
  }, [selectedSupplierId, showAllShops, sortedShops]);

  const filteredQuotes = useMemo(() => {
    const items: ComparisonQuoteItem[] = comparison?.items ? [...comparison.items] : [];
    return items
      .filter((it) => {
        const exp = Boolean(it.expired || formatCountdown(it.expires_at, nowMs).expired);
        if (hideExpired && exp) return false;
        if (filterVerifiedOnly && !it.verified_supplier) return false;
        if (filterShortlistedOnly && !it.favorited) return false;
        if (filterCondition !== "all" && (it.condition || "new").toLowerCase() !== filterCondition) return false;
        return true;
      })
      .sort((a, b) => {
        if (sortBy === "price_asc") return (a.total_cost ?? 1e12) - (b.total_cost ?? 1e12);
        if (sortBy === "price_desc") return (b.total_cost ?? -1) - (a.total_cost ?? -1);
        if (sortBy === "distance") return (a.distance_m ?? 1e12) - (b.distance_m ?? 1e12);
        if (sortBy === "rating") return (b.rating ?? 0) - (a.rating ?? 0);
        return (b.overall ?? 0) - (a.overall ?? 0);
      });
  }, [comparison, sortBy, filterCondition, filterVerifiedOnly, filterShortlistedOnly, hideExpired, nowMs]);

  const bestValueSupplierId =
    comparison?.best_overall?.selected_supplier_id || comparison?.cheapest_suitable?.selected_supplier_id || null;

  return (
    <div className="space-y-5">
      {notice && (
        <div className="rounded-xl border border-slate-200 bg-slate-900 px-4 py-2.5 text-xs text-white flex items-center justify-between shadow-sm">
          <span>{notice}</span>
          <button onClick={() => setNotice(null)} className="text-slate-300 hover:text-white underline ml-4 shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {/* Compact Top Search & Location Panel */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <h1 className="text-base sm:text-lg font-bold text-slate-900">Find Car &amp; Spare Parts</h1>
            <span className="hidden sm:inline-block text-xs text-slate-400">·</span>
            <span className="hidden sm:inline-block text-xs text-slate-500">
              Match nearby shops, request quotes &amp; compare
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2.5 py-1 text-slate-700 font-medium tabular-nums">
              <MapPin className="h-3.5 w-3.5 text-blue-600" />
              {gpsStatus === "detecting"
                ? "Detecting GPS..."
                : `${userLocation.lat.toFixed(4)}, ${userLocation.lng.toFixed(4)}`}
            </span>
            <button
              type="button"
              onClick={onRequestGps}
              className="rounded-lg border border-slate-200 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
            >
              Use GPS
            </button>
            {(canExpandRadius || radiusKm < 10) && (
              <button
                type="button"
                onClick={expandSearchTo10Km}
                disabled={loading}
                className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 font-semibold text-blue-700 hover:bg-blue-100"
              >
                <Expand className="h-3 w-3" /> 10 km
              </button>
            )}
          </div>
        </div>

        <form onSubmit={sendTextSearch} className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              value={textQuery}
              onChange={(e) => setTextQuery(e.target.value)}
              placeholder="Search brake pads, oil filter, spark plug, 6205 bearing..."
              className="w-full rounded-xl border border-slate-300 pl-9 pr-3 py-2 text-sm focus:border-blue-600 focus:outline-none"
            />
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={toggleVoice}
              className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium border ${
                recording
                  ? "bg-red-600 text-white border-red-600 animate-pulse"
                  : "bg-slate-50 text-slate-700 border-slate-300 hover:bg-slate-100"
              }`}
            >
              {recording ? <Square className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
              <span className="hidden sm:inline">{recording ? "Stop" : "Voice"}</span>
            </button>
            <label className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 cursor-pointer">
              <Camera className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Photo</span>
              <input type="file" accept="image/*" className="hidden" onChange={handleImageUpload} />
            </label>
            <button
              type="submit"
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 transition"
            >
              <Sparkles className="h-3.5 w-3.5" /> {loading ? "Searching..." : "Search"}
            </button>
          </div>
        </form>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span className="text-slate-400 mr-1">Try:</span>
          {["Car brake pads", "Car oil filter", "Iridium spark plug", "Ball bearing 6205"].map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setTextQuery(ex)}
              className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-600 hover:bg-slate-200 transition"
            >
              {ex}
            </button>
          ))}
        </div>

        {(suppliers.length > 0 || missing.length > 0 || requiresConfirm || warnings.length > 0) && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs sm:text-sm text-slate-800 font-medium">{agentText}</p>
              {ttsAudioSrc && <audio controls src={ttsAudioSrc} autoPlay className="h-8" />}
            </div>

            {partRequest && (partRequest.part_name || partRequest.model_number) && (
              <div className="flex flex-wrap gap-1.5 text-[11px]">
                {partRequest.part_name && (
                  <span className="rounded-lg bg-white border border-slate-200 px-2 py-0.5 font-medium">
                    Part: {partRequest.part_name}
                  </span>
                )}
                {partRequest.model_number && (
                  <span className="rounded-lg bg-white border border-slate-200 px-2 py-0.5 font-medium">
                    Model: {partRequest.model_number}
                  </span>
                )}
                {partRequest.quantity && (
                  <span className="rounded-lg bg-white border border-slate-200 px-2 py-0.5 font-medium">
                    Qty: {partRequest.quantity}
                  </span>
                )}
              </div>
            )}

            {requiresConfirm && identifiedPart && (
              <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs space-y-2">
                <div className="font-semibold text-amber-900">
                  Identified: {identifiedPart.component_name || "Unknown"} ({Math.round((identifiedPart.confidence || 0) * 100)}% confidence)
                  {identifiedPart.possible_model ? ` · Model: ${identifiedPart.possible_model}` : ""}
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => sendClarification(true)}
                    className="rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white"
                  >
                    Confirm &amp; Search
                  </button>
                  <button
                    onClick={() => sendClarification(false)}
                    className="rounded-lg border bg-white px-3 py-1.5"
                  >
                    Enter model manually
                  </button>
                </div>
              </div>
            )}

            {missing.length > 0 && sessionId && (
              <div className="flex gap-2">
                <input
                  value={clarifyAnswer}
                  onChange={(e) => setClarifyAnswer(e.target.value)}
                  placeholder={`Provide ${missing[0]}...`}
                  className="flex-1 rounded-xl border bg-white px-3 py-1.5 text-sm"
                />
                <button
                  onClick={() => sendClarification()}
                  className="rounded-xl bg-slate-900 px-4 py-1.5 text-xs font-semibold text-white"
                >
                  Continue
                </button>
              </div>
            )}

            {warnings.length > 0 && <div className="text-xs text-amber-700">{warnings.join(" ")}</div>}
          </div>
        )}
      </div>

      {/* Summary Strip */}
      <div className="rounded-2xl border border-slate-200 bg-white px-4 py-3 shadow-xs flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 sm:gap-3 text-xs">
          <div className="inline-flex items-center gap-1.5 font-bold text-slate-900">
            <Store className="h-4 w-4 text-blue-600" />
            <span className="tabular-nums">{sortedShops.length}</span>{" "}
            {suppliers.length > 0 ? "matching shops" : "shops found"}
          </div>
          <span className="text-slate-300">|</span>
          <div className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
            Radius: <strong className="text-slate-900 tabular-nums">{radiusKm} km</strong>
          </div>
          <div className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 font-medium text-emerald-800">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
            <strong className="tabular-nums">{verifiedCount}</strong> verified
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <SlidersHorizontal className="h-3.5 w-3.5 text-slate-500" />
            <select
              aria-label="Sort shops"
              value={shopSort}
              onChange={(e) => setShopSort(e.target.value as any)}
              className="bg-transparent font-medium text-slate-700 focus:outline-none"
            >
              <option value="stock_match">Sort: Stock Match</option>
              <option value="distance">Sort: Distance</option>
              <option value="rating">Sort: Rating</option>
            </select>
          </div>
          <button
            type="button"
            onClick={() => setShowMultiQuotePanel((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-semibold transition ${
              showMultiQuotePanel || selectedListedItems.length > 0 || unlistedQuoteItems.some((x) => x.checked)
                ? "border-blue-300 bg-blue-50 text-blue-800"
                : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            <Plus className="h-3.5 w-3.5" />
            Multi-Part Quote
            {(selectedListedItems.length + unlistedQuoteItems.filter((x) => x.checked).length) > 0 && (
              <span className="rounded-full bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold text-white tabular-nums">
                {selectedListedItems.length + unlistedQuoteItems.filter((x) => x.checked).length}
              </span>
            )}
          </button>
          {(multiSelectedIds.length > 0 || selectedListedItems.length > 0 || unlistedQuoteItems.some((x) => x.checked)) && (
            <button
              type="button"
              onClick={requestQuotesMultiShop}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-700 shadow-xs"
            >
              <Send className="h-3.5 w-3.5" />{" "}
              {selectedListedItems.length + unlistedQuoteItems.filter((x) => x.checked).length > 0
                ? `Request Quotes (${selectedListedItems.length + unlistedQuoteItems.filter((x) => x.checked).length} items)`
                : `Request Quotes (${multiSelectedIds.length})`}
            </button>
          )}
          {sessionId && (
            <button
              type="button"
              onClick={() => refreshSession(sessionId)}
              className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          )}
        </div>
      </div>

      {/* Multi-Select Unlisted Parts & Quote Bundle Tray */}
      {(showMultiQuotePanel || selectedListedItems.length > 0 || unlistedQuoteItems.length > 0) && (
        <div className="rounded-2xl border border-blue-200 bg-blue-50/40 p-4 space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-bold text-slate-900 text-sm">Multi-Part Quote Basket</h3>
              <p className="text-slate-600">
                Add unlisted spare parts and/or check listed items &amp; shop cards below, then click{" "}
                <strong>Request Quotes</strong> to send one combined request per shop. Single-item{" "}
                <strong>Ask Availability</strong> stays separate.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowMultiQuotePanel((p) => !p)}
              className="text-slate-500 hover:text-slate-800 font-semibold"
            >
              {showMultiQuotePanel ? "Hide form" : "Add unlisted part"}
            </button>
          </div>

          {showMultiQuotePanel && (
            <form onSubmit={addUnlistedQuotePart} className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-end bg-white rounded-xl border border-blue-100 p-3">
              <div className="sm:col-span-4">
                <label className="block font-semibold text-slate-700 mb-1">Unlisted Part Name *</label>
                <input
                  value={multiDraftPartName}
                  onChange={(e) => setMultiDraftPartName(e.target.value)}
                  placeholder="e.g. Front Brake Pad Set"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                />
              </div>
              <div className="sm:col-span-3">
                <label className="block font-semibold text-slate-700 mb-1">Part / Model No.</label>
                <input
                  value={multiDraftModel}
                  onChange={(e) => setMultiDraftModel(e.target.value)}
                  placeholder="Optional OEM / part code"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                />
              </div>
              <div className="sm:col-span-3">
                <label className="block font-semibold text-slate-700 mb-1">Details / Vehicle</label>
                <input
                  value={multiDraftDetails}
                  onChange={(e) => setMultiDraftDetails(e.target.value)}
                  placeholder="e.g. Swift 2021, OEM preferred"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                />
              </div>
              <div className="sm:col-span-1">
                <label className="block font-semibold text-slate-700 mb-1">Qty</label>
                <input
                  type="number"
                  min={1}
                  value={multiDraftQty}
                  onChange={(e) => setMultiDraftQty(Math.max(1, Number(e.target.value) || 1))}
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-xs"
                />
              </div>
              <div className="sm:col-span-1">
                <button
                  type="submit"
                  className="w-full inline-flex items-center justify-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1.5 font-semibold text-white hover:bg-slate-800"
                >
                  <Plus className="h-3.5 w-3.5" /> Add
                </button>
              </div>
            </form>
          )}

          {(unlistedQuoteItems.length > 0 || selectedListedItems.length > 0) && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-2">
                {unlistedQuoteItems.map((u) => (
                  <label
                    key={u.id}
                    className={`inline-flex items-center gap-2 rounded-xl border px-2.5 py-1.5 cursor-pointer transition ${
                      u.checked ? "border-blue-400 bg-white text-slate-900 shadow-2xs" : "border-slate-200 bg-slate-50 text-slate-500"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={u.checked}
                      onChange={(e) => {
                        const next = e.target.checked;
                        setUnlistedQuoteItems((prev) =>
                          prev.map((x) => (x.id === u.id ? { ...x, checked: next } : x))
                        );
                      }}
                      className="rounded border-slate-300 text-blue-600"
                    />
                    <span className="font-semibold">
                      {u.quantity}x {u.part_name}
                    </span>
                    {u.model_number && <span className="text-slate-500">({u.model_number})</span>}
                    <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                      Unlisted
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.preventDefault();
                        setUnlistedQuoteItems((prev) => prev.filter((x) => x.id !== u.id));
                      }}
                      className="text-slate-400 hover:text-red-600"
                      title="Remove item"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </label>
                ))}

                {selectedListedItems.map((it) => (
                  <div
                    key={it.key}
                    className="inline-flex items-center gap-2 rounded-xl border border-emerald-300 bg-white px-2.5 py-1.5 text-slate-900"
                  >
                    <input
                      type="checkbox"
                      checked
                      onChange={() => setSelectedListedItems((prev) => prev.filter((x) => x.key !== it.key))}
                      className="rounded border-slate-300 text-blue-600"
                    />
                    <span className="font-semibold">
                      {it.quantity}x {it.part_name}
                    </span>
                    <span className="text-slate-500">@ {it.supplier_name}</span>
                  </div>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <input
                  value={multiQuoteNote}
                  onChange={(e) => setMultiQuoteNote(e.target.value)}
                  placeholder="Optional note for dealer(s), e.g., need OEM / urgent delivery..."
                  className="flex-1 min-w-[220px] rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs"
                />
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-slate-600">
                    {multiSelectedIds.length > 0
                      ? `${multiSelectedIds.length} shop(s) checked`
                      : selectedListedItems.length > 0
                        ? "Routed to item shop(s)"
                        : "Check shop card(s) below"}
                  </span>
                  <button
                    type="button"
                    onClick={requestQuotesMultiShop}
                    disabled={loading}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" /> Request Quotes
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Sticky Map + Scannable Shop List */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className="lg:col-span-5 lg:sticky lg:top-20 lg:self-start">
          <GoogleMapPanel
            mapData={mapData}
            userLocation={userLocation}
            selectedSupplierId={selectedSupplierId}
            selectionNonce={selectionNonce}
            onSelectMarker={handleSelectFromMap}
          />
        </div>

        <div className="lg:col-span-7 space-y-3">
          {loading || (initialLoading && rawShops.length === 0) ? (
            <div className="space-y-3" aria-label="Loading shops">
              {[0, 1, 2, 3].map((idx) => (
                <div key={idx} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs animate-pulse space-y-3">
                  <div className="flex items-center justify-between gap-3">
                    <div className="h-4 w-48 rounded bg-slate-200" />
                    <div className="h-4 w-16 rounded bg-slate-200" />
                  </div>
                  <div className="h-3 w-64 rounded bg-slate-100" />
                  <div className="flex items-center justify-between pt-2 border-t border-slate-100">
                    <div className="h-7 w-28 rounded-xl bg-slate-200" />
                    <div className="flex gap-2">
                      <div className="h-7 w-14 rounded-lg bg-slate-100" />
                      <div className="h-7 w-16 rounded-lg bg-slate-100" />
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : sortedShops.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center space-y-3">
              <Store className="h-8 w-8 text-slate-300 mx-auto" />
              <div className="text-sm font-semibold text-slate-800">No shops found within {radiusKm} km</div>
              <p className="text-xs text-slate-500 max-w-md mx-auto">
                Try expanding the search radius to 10 km or updating your active GPS coordinates.
              </p>
              {radiusKm < 10 && (
                <button
                  type="button"
                  onClick={expandSearchTo10Km}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                >
                  <Expand className="h-3.5 w-3.5" /> Expand Search to 10 km
                </button>
              )}
            </div>
          ) : (
            <>
              {visibleShops.map((s, idx) => {
                const sid = s.supplier_id || s.id || "";
                const isSelected = selectedSupplierId === sid;
                const isChecked = multiSelectedIds.includes(sid);
                const statusEntry = commStatus?.suppliers?.find((x: any) => x.supplier_id === sid);
                const waLink = waLinks[sid];
                const stockMeta = stockBadgeMeta(s.inventory_status);
                const displayRank = s.rank || (idx < 10 ? idx + 1 : null);

                return (
                  <div
                    key={sid}
                    ref={(el) => {
                      shopCardRefs.current[sid] = el;
                    }}
                    onClick={() => {
                      setSelectedSupplierId(sid);
                      setSelectionNonce((n) => n + 1);
                    }}
                    className={`rounded-2xl border bg-white p-4 shadow-xs transition cursor-pointer ${
                      isSelected ? "border-blue-500 ring-2 ring-blue-100" : "border-slate-200 hover:border-slate-300"
                    }`}
                  >
                    {/* First line: checkbox, rank, name, verified badge, distance */}
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onClick={(e) => e.stopPropagation()}
                          onChange={(e) => {
                            setMultiSelectedIds((prev) =>
                              e.target.checked ? [...prev, sid] : prev.filter((x) => x !== sid)
                            );
                          }}
                          className="h-4 w-4 shrink-0 rounded border-slate-300 text-blue-600"
                          title="Select shop to request quote"
                        />
                        {displayRank && displayRank <= 10 && (
                          <span className="shrink-0 rounded-md bg-slate-900 px-1.5 py-0.5 text-[10px] font-bold text-white tabular-nums">
                            #{displayRank}
                          </span>
                        )}
                        <span className="font-bold text-sm sm:text-base text-slate-900 truncate">{s.name}</span>
                        <div className="shrink-0">
                          <VerifiedBadge
                            verified={Boolean(s.verified_supplier || s.verified)}
                            badge={s.verification_badge}
                            compact
                          />
                        </div>
                      </div>
                      <span className="shrink-0 text-xs font-semibold text-slate-700 tabular-nums whitespace-nowrap">
                        {(s.distance_m / 1000).toFixed(1)} km
                        {s.travel_time_s ? ` · ~${Math.max(1, Math.round(s.travel_time_s / 60))}m` : ""}
                      </span>
                    </div>

                    {/* Second line: truncated address & hours */}
                    <div className="mt-1 flex items-center justify-between gap-2 text-xs text-slate-500 pl-6">
                      <p className="truncate">
                        {s.address || "Address on map"} · {s.pickup_window_text || "Mon–Sat, 9:30 AM – 7:00 PM"}
                      </p>
                      {s.rating != null && (
                        <span className="shrink-0 font-medium text-slate-600 tabular-nums">
                          ★ {s.rating} {s.review_count ? `(${s.review_count})` : ""}
                        </span>
                      )}
                    </div>

                    {/* Third line: stock status pill & delivery/contact status */}
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 pl-6">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${stockMeta.cls}`}>
                          {stockMeta.label}
                        </span>
                        <span className="text-[11px] text-slate-500">
                          {s.offers_delivery !== false
                            ? `Delivery${s.default_delivery_fee ? ` ~₹${s.default_delivery_fee}` : ""}`
                            : "Pickup only"}
                        </span>
                      </div>
                      {statusEntry?.contact_status && (
                        <span className="rounded-full bg-blue-50 border border-blue-200 px-2.5 py-0.5 text-[11px] font-semibold text-blue-700 capitalize">
                          {statusEntry.contact_status.replace(/_/g, " ")}
                        </span>
                      )}
                    </div>

                    {s.inventory && s.inventory.length > 0 && (
                      <div
                        className="mt-2.5 ml-6 rounded-xl bg-emerald-50/50 border border-emerald-200/80 p-2 space-y-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="flex items-center justify-between px-1 text-[10px] font-semibold uppercase tracking-wide text-emerald-800">
                          <span>Listed Products (Click item for details)</span>
                          {s.total_products_count && s.total_products_count > s.inventory.length ? (
                            <button
                              type="button"
                              onClick={() => openShopCatalog(s)}
                              className="text-blue-700 hover:underline font-semibold normal-case"
                            >
                              Browse all {s.total_products_count} items
                            </button>
                          ) : null}
                        </div>
                        {s.inventory.slice(0, 3).map((inv, invIdx) => {
                          const invId = inv.inventory_id || inv.id;
                          const itemKey = `${sid}::${invId || `${inv.part_name}::${invIdx}`}`;
                          const isItemChecked = selectedListedItems.some((x) => x.key === itemKey);
                          const inStock = inv.quantity == null || Number(inv.quantity) > 0;
                          const canPurchase = Boolean(invId) && inv.unit_price != null && Number(inv.unit_price) > 0 && inStock;
                          return (
                            <div
                              key={invId || invIdx}
                              onClick={() => openProductDetail(s, inv)}
                              role="button"
                              tabIndex={0}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault();
                                  openProductDetail(s, inv);
                                }
                              }}
                              className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-xs text-slate-800 hover:border-blue-300 hover:bg-blue-50/40 cursor-pointer transition ${
                                isItemChecked ? "border-blue-400 bg-blue-50/50" : "border-emerald-100 bg-white"
                              }`}
                            >
                              <div className="flex items-center gap-2 min-w-0 flex-1">
                                <input
                                  type="checkbox"
                                  checked={isItemChecked}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={() => toggleListedItemForQuote(s, inv, invIdx)}
                                  className="h-3.5 w-3.5 shrink-0 rounded border-slate-300 text-blue-600"
                                  title="Check item for multi-part Request Quotes"
                                />
                                {inv.image_url ? (
                                  <img
                                    src={inv.image_url}
                                    alt={inv.part_name}
                                    onError={(e) => {
                                      (e.currentTarget as HTMLImageElement).style.display = "none";
                                    }}
                                    className="h-8 w-8 rounded-md object-cover border border-slate-200 shrink-0"
                                  />
                                ) : (
                                  <div className="h-8 w-8 rounded-md bg-slate-100 text-slate-500 flex items-center justify-center shrink-0">
                                    <Package className="h-4 w-4" />
                                  </div>
                                )}
                                <div className="min-w-0">
                                  <div className="font-semibold text-slate-900 truncate">
                                    {inv.part_name} {inv.model_number ? `(${inv.model_number})` : ""}
                                  </div>
                                  <div className="text-[11px] text-slate-500 flex flex-wrap items-center gap-1.5">
                                    <span className="capitalize">{inv.condition || "new"}</span>
                                    <span>·</span>
                                    <span className={inStock ? "text-emerald-700 font-medium" : "text-red-600 font-medium"}>
                                      {inv.quantity != null ? (inv.quantity > 0 ? `${inv.quantity} pcs left` : "Out of stock") : "In stock"}
                                    </span>
                                  </div>
                                </div>
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0" onClick={(e) => e.stopPropagation()}>
                                <span className="font-bold text-slate-900 tabular-nums mr-1">
                                  {inv.unit_price != null ? `₹${Number(inv.unit_price).toLocaleString()}` : "Price on req."}
                                </span>
                                {canPurchase ? (
                                  <>
                                    <button
                                      type="button"
                                      onClick={() => handleAddToCart(s, inv, 1)}
                                      disabled={cartAdding}
                                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-slate-800 hover:bg-slate-50"
                                      title="Add to Cart"
                                    >
                                      <ShoppingCart className="h-3 w-3 text-blue-600" /> + Cart
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => openDirectCheckout(s, inv, 1)}
                                      className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-800"
                                    >
                                      Buy Now
                                    </button>
                                  </>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => openAskAvailabilityModal(s, inv)}
                                    className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2 py-1 text-[11px] font-semibold text-blue-700 hover:bg-blue-100"
                                  >
                                    Ask Availability
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })}
                        {(s.inventory.length > 3 || (s.total_products_count && s.total_products_count > 3)) && (
                          <button
                            type="button"
                            onClick={() => openShopCatalog(s)}
                            className="w-full rounded-lg border border-emerald-200 bg-white py-1.5 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-50 transition"
                          >
                            View Full Catalog ({s.total_products_count || s.inventory.length} products)
                          </button>
                        )}
                      </div>
                    )}

                    {waLink && (
                      <div className="mt-2 ml-6 flex flex-wrap items-center gap-2 rounded-xl bg-emerald-50 border border-emerald-200 px-3 py-1.5 text-xs">
                        <a href={waLink.link} target="_blank" rel="noreferrer" className="font-semibold text-emerald-800 underline">
                          Open WhatsApp Message
                        </a>
                        {!waLink.confirmed && (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              confirmClickToChatSent(sid);
                            }}
                            className="rounded-lg bg-emerald-700 px-2.5 py-0.5 text-white font-semibold"
                          >
                            Mark Sent
                          </button>
                        )}
                      </div>
                    )}

                    {/* Primary action + Secondary action row */}
                    <div
                      className="mt-3 pt-2.5 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-xs pl-0 sm:pl-6"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        {s.source !== "google_maps" && (
                          <button
                            type="button"
                            onClick={() => openShopCatalog(s)}
                            className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-3.5 py-1.5 font-semibold text-white hover:bg-slate-800 shadow-xs transition"
                          >
                            <ShoppingBag className="h-3.5 w-3.5" /> Browse Products
                            {s.total_products_count ? ` (${s.total_products_count})` : ""}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => openAskAvailabilityModal(s)}
                          className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-1.5 font-semibold text-white hover:bg-blue-700 shadow-xs transition"
                        >
                          <Send className="h-3.5 w-3.5" /> Ask Availability
                        </button>
                        {cart && cart.total_units > 0 && onOpenCart && (
                          <button
                            type="button"
                            onClick={onOpenCart}
                            className="inline-flex items-center gap-1.5 rounded-xl border border-blue-200 bg-blue-50 px-3 py-1.5 font-semibold text-blue-800 hover:bg-blue-100"
                          >
                            <ShoppingCart className="h-3.5 w-3.5" /> Cart ({cart.total_units})
                          </button>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => callShop(s)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                        >
                          <Phone className="h-3 w-3 text-blue-600" /> Call
                        </button>
                        <button
                          type="button"
                          onClick={() => openWhatsAppShop(s)}
                          className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50/70 px-2.5 py-1.5 font-medium text-emerald-800 hover:bg-emerald-100"
                        >
                          <MessageCircle className="h-3 w-3" /> Message
                        </button>
                        <button
                          type="button"
                          onClick={() => setChatSupplier(s)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                        >
                          <MessageSquare className="h-3 w-3" /> Chat
                        </button>
                        <button
                          type="button"
                          onClick={() => setReviewTarget({ supplierId: sid, name: s.name })}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-600 hover:bg-slate-50"
                        >
                          <Star className="h-3 w-3 text-amber-500" /> Review
                        </button>
                        {statusEntry && (
                          <button
                            type="button"
                            onClick={() => setManualQuoteFor(statusEntry.selected_supplier_id)}
                            className="rounded-lg border border-dashed border-slate-300 px-2.5 py-1.5 font-medium text-slate-600 hover:bg-slate-50"
                          >
                            Record Quote
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}

              {sortedShops.length > 10 && (
                <div className="pt-1 flex justify-center">
                  <button
                    type="button"
                    onClick={() => setShowAllShops((prev) => !prev)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-xs transition"
                  >
                    {showAllShops ? (
                      <>
                        <ChevronUp className="h-4 w-4 text-blue-600" /> Show top 10 only
                      </>
                    ) : (
                      <>
                        <ChevronDown className="h-4 w-4 text-blue-600" /> Show more ({sortedShops.length - 10} more shops)
                      </>
                    )}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* Quote & Compare Workbench */}
      {(quotations.length > 0 || comparison) && (
        <div className="rounded-2xl border border-slate-200 bg-white p-4 sm:p-5 shadow-xs space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Scale className="h-5 w-5 text-blue-600" />
              <div>
                <h2 className="font-bold text-slate-900">Quote &amp; Compare ({filteredQuotes.length})</h2>
                <p className="text-xs text-slate-500">
                  Compare side-by-side prices, condition, pickup/delivery ETA, and expiry before ordering.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <div className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5">
                <SlidersHorizontal className="h-3.5 w-3.5 text-slate-500" />
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value as any)}
                  className="bg-transparent font-medium text-slate-700 focus:outline-none"
                >
                  <option value="overall">Sort: Best Overall</option>
                  <option value="price_asc">Price: Low to High</option>
                  <option value="price_desc">Price: High to Low</option>
                  <option value="distance">Distance: Nearest</option>
                  <option value="rating">Rating: Highest</option>
                </select>
              </div>
              <select
                value={filterCondition}
                onChange={(e) => setFilterCondition(e.target.value)}
                className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700"
              >
                <option value="all">All Conditions</option>
                <option value="new">New</option>
                <option value="used">Used</option>
                <option value="surplus">Surplus</option>
                <option value="refurbished">Refurbished</option>
              </select>
              <label className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-2.5 py-1.5 cursor-pointer">
                <input type="checkbox" checked={filterVerifiedOnly} onChange={(e) => setFilterVerifiedOnly(e.target.checked)} />
                <span>Verified</span>
              </label>
              <label className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-2.5 py-1.5 cursor-pointer">
                <input type="checkbox" checked={filterShortlistedOnly} onChange={(e) => setFilterShortlistedOnly(e.target.checked)} />
                <span>Shortlisted</span>
              </label>
              <label className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-2.5 py-1.5 cursor-pointer">
                <input type="checkbox" checked={hideExpired} onChange={(e) => setHideExpired(e.target.checked)} />
                <span>Hide Expired</span>
              </label>
              <button
                onClick={runComparison}
                className="inline-flex items-center gap-1 rounded-xl bg-slate-900 px-3 py-1.5 font-semibold text-white hover:bg-slate-800"
              >
                <RefreshCw className="h-3.5 w-3.5" /> Re-compare
              </button>
            </div>
          </div>

          {comparison && (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
              {[
                { label: "Best Overall", val: comparison.best_overall, highlight: true },
                { label: "Cheapest", val: comparison.cheapest_suitable, highlight: false },
                { label: "Nearest", val: comparison.nearest_suitable, highlight: false },
                { label: "Best Quality", val: comparison.best_verified_quality, highlight: false },
              ].map((b) => (
                <div
                  key={b.label}
                  className={`rounded-xl border p-3 ${
                    b.highlight ? "border-blue-200 bg-blue-50/50" : "border-slate-200 bg-slate-50"
                  }`}
                >
                  <div className={`font-medium ${b.highlight ? "text-blue-700" : "text-slate-500"}`}>{b.label}</div>
                  <div className="mt-1 font-bold text-slate-900">{b.val?.name || "—"}</div>
                  <div className="mt-0.5 text-slate-600 line-clamp-2">{b.val?.why || "Awaiting complete quote."}</div>
                </div>
              ))}
            </div>
          )}

          {/* Desktop Comparison Table */}
          <div className="hidden md:block overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-500">
                <tr>
                  <th className="py-2.5 px-3 font-semibold">Supplier</th>
                  <th className="py-2.5 px-3 font-semibold">Price &amp; Total</th>
                  <th className="py-2.5 px-3 font-semibold">Condition &amp; Stock</th>
                  <th className="py-2.5 px-3 font-semibold">Pickup / Delivery ETA</th>
                  <th className="py-2.5 px-3 font-semibold">Validity</th>
                  <th className="py-2.5 px-3 font-semibold text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredQuotes.map((item) => {
                  const countdown = formatCountdown(item.expires_at, nowMs);
                  const isExpired = Boolean(item.expired || countdown.expired);
                  const isBestValue = Boolean(bestValueSupplierId && item.selected_supplier_id === bestValueSupplierId && !isExpired);
                  return (
                    <tr
                      key={item.quotation_id}
                      className={
                        isExpired
                          ? "bg-red-50/30 opacity-80"
                          : isBestValue
                            ? "bg-blue-50/60"
                            : "bg-white hover:bg-slate-50/70"
                      }
                    >
                      <td className="py-3 px-3 align-top">
                        <div className="flex items-start gap-2">
                          <button
                            type="button"
                            onClick={() => toggleFavoriteQuote(item.quotation_id, Boolean(item.favorited))}
                            className={`mt-0.5 rounded-full p-1 border transition ${
                              item.favorited
                                ? "border-rose-200 bg-rose-50 text-rose-600"
                                : "border-slate-200 text-slate-400 hover:text-rose-500"
                            }`}
                            title={item.favorited ? "Remove from shortlist" : "Shortlist quote"}
                          >
                            <Heart className={`h-3.5 w-3.5 ${item.favorited ? "fill-rose-500" : ""}`} />
                          </button>
                          <div>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-bold text-slate-900">{item.name}</span>
                              {isBestValue && (
                                <span className="rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-bold text-white">
                                  Best Value
                                </span>
                              )}
                              <VerifiedBadge verified={item.verified_supplier} badge={item.verification_badge} compact />
                            </div>
                            <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                              {(item.distance_m / 1000).toFixed(1)} km away
                              {item.rating != null ? ` · ★ ${item.rating}` : ""}
                            </div>
                            {item.ineligible_reason && !isExpired && (
                              <div className="text-[11px] text-amber-700 mt-1">{item.ineligible_reason}</div>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-3 align-top tabular-nums">
                        <div className="font-bold text-slate-900">
                          {item.unit_price != null ? `₹${item.unit_price.toLocaleString()}` : "N/A"}
                          <span className="text-[11px] font-normal text-slate-500"> / unit</span>
                        </div>
                        {item.total_cost != null && (
                          <div className="text-[11px] text-slate-600 mt-0.5">
                            Total: <strong>₹{item.total_cost.toLocaleString()}</strong>
                          </div>
                        )}
                        {item.shipping_cost != null && (
                          <div className="text-[11px] text-slate-500">Delivery: ₹{item.shipping_cost}</div>
                        )}
                      </td>
                      <td className="py-3 px-3 align-top">
                        <div className="font-semibold text-slate-800 capitalize">
                          {item.condition || "new"} · {item.availability.replace(/_/g, " ")}
                        </div>
                        {item.stock_quantity != null && (
                          <div className="text-[11px] text-slate-500 mt-0.5">{item.stock_quantity} pcs ready</div>
                        )}
                      </td>
                      <td className="py-3 px-3 align-top">
                        <div className="font-medium text-slate-800">
                          {item.delivery_text ||
                            (item.delivery_days != null
                              ? item.delivery_days === 0
                                ? "Same day"
                                : `${item.delivery_days} day(s)`
                              : item.pickup_window || "Same day")}
                        </div>
                        {item.pickup_window && (
                          <div className="text-[11px] text-slate-500 mt-0.5">{item.pickup_window}</div>
                        )}
                      </td>
                      <td className="py-3 px-3 align-top">
                        <span
                          className={`inline-flex items-center gap-1 font-semibold ${
                            isExpired ? "text-red-600" : "text-emerald-700"
                          }`}
                        >
                          <Clock className="h-3 w-3" /> {countdown.label}
                        </span>
                      </td>
                      <td className="py-3 px-3 align-top text-right">
                        {isExpired ? (
                          <button
                            type="button"
                            onClick={() => {
                              const target = sortedShops.find((x) => (x.supplier_id || x.id) === item.supplier_id);
                              if (target) setAskTarget(target);
                            }}
                            className="rounded-lg border border-red-200 bg-white px-2.5 py-1.5 font-semibold text-red-700 hover:bg-red-50"
                          >
                            Request Fresh Quote
                          </button>
                        ) : (
                          <div className="inline-flex flex-wrap justify-end gap-1.5">
                            <button
                              type="button"
                              disabled={item.unit_price == null}
                              onClick={() => openCheckout(item, "pickup")}
                              className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1.5 font-semibold text-white hover:bg-slate-800 disabled:opacity-40"
                            >
                              <Navigation className="h-3 w-3" /> Pickup
                            </button>
                            {item.offers_delivery && (
                              <button
                                type="button"
                                disabled={item.unit_price == null || item.shipping_cost == null}
                                onClick={() => openCheckout(item, "courier")}
                                className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-40"
                              >
                                <Truck className="h-3 w-3" /> Deliver
                              </button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile Comparison Card Grid */}
          <div className="md:hidden grid grid-cols-1 gap-3">
            {filteredQuotes.map((item) => {
              const countdown = formatCountdown(item.expires_at, nowMs);
              const isExpired = Boolean(item.expired || countdown.expired);
              const isBestValue = Boolean(bestValueSupplierId && item.selected_supplier_id === bestValueSupplierId && !isExpired);
              return (
                <div
                  key={item.quotation_id}
                  className={`rounded-2xl border p-4 flex flex-col justify-between space-y-3 ${
                    isExpired
                      ? "border-red-200 bg-red-50/20 opacity-85"
                      : isBestValue
                        ? "border-blue-400 ring-2 ring-blue-100 bg-blue-50/25"
                        : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-bold text-slate-900">{item.name}</span>
                        {isBestValue && (
                          <span className="rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-bold text-white">
                            Best Value
                          </span>
                        )}
                        <VerifiedBadge verified={item.verified_supplier} badge={item.verification_badge} compact />
                      </div>
                      <div className="text-xs text-slate-500 mt-0.5">
                        {(item.distance_m / 1000).toFixed(1)} km away
                        {item.rating != null ? ` · ★ ${item.rating}` : ""}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => toggleFavoriteQuote(item.quotation_id, Boolean(item.favorited))}
                      className={`rounded-full p-1.5 border transition ${
                        item.favorited
                          ? "border-rose-200 bg-rose-50 text-rose-600"
                          : "border-slate-200 text-slate-400 hover:text-rose-500"
                      }`}
                    >
                      <Heart className={`h-4 w-4 ${item.favorited ? "fill-rose-500" : ""}`} />
                    </button>
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-xs rounded-xl bg-slate-50 p-3 border border-slate-100">
                    <div>
                      <div className="text-slate-500">Price</div>
                      <div className="font-bold text-slate-900 text-sm">
                        {item.unit_price != null ? `₹${item.unit_price.toLocaleString()}` : "N/A"}
                      </div>
                      {item.total_cost != null && (
                        <div className="text-[11px] text-slate-600">Total: ₹{item.total_cost.toLocaleString()}</div>
                      )}
                    </div>
                    <div>
                      <div className="text-slate-500">Stock</div>
                      <div className="font-semibold text-slate-800 capitalize">
                        {item.condition || "new"} · {item.availability.replace(/_/g, " ")}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">ETA</div>
                      <div className="font-medium text-slate-800">
                        {item.delivery_text || (item.delivery_days != null ? `${item.delivery_days}d` : "Same day")}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Validity</div>
                      <div className={`font-semibold ${isExpired ? "text-red-600" : "text-emerald-700"}`}>
                        {countdown.label}
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-2 text-xs">
                    {isExpired ? (
                      <button
                        type="button"
                        onClick={() => {
                          const target = sortedShops.find((x) => (x.supplier_id || x.id) === item.supplier_id);
                          if (target) openAskAvailabilityModal(target);
                        }}
                        className="w-full rounded-xl border border-red-200 bg-white py-2 font-semibold text-red-700 hover:bg-red-50"
                      >
                        Expired — Request Fresh Quote
                      </button>
                    ) : (
                      <>
                        <button
                          type="button"
                          disabled={item.unit_price == null}
                          onClick={() => openCheckout(item, "pickup")}
                          className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl bg-slate-900 px-3 py-2 font-semibold text-white hover:bg-slate-800 disabled:opacity-40"
                        >
                          <Navigation className="h-3.5 w-3.5" /> Reserve Pickup
                        </button>
                        {item.offers_delivery && (
                          <button
                            type="button"
                            disabled={item.unit_price == null || item.shipping_cost == null}
                            onClick={() => openCheckout(item, "courier")}
                            className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl bg-blue-600 px-3 py-2 font-semibold text-white hover:bg-blue-700 disabled:opacity-40"
                          >
                            <Truck className="h-3.5 w-3.5" /> Order Delivery
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Active Order Confirmation & Real-Time Tracking */}
      {activeOrder && (
        <div ref={orderCardRef} className="space-y-3">
          {createdCheckoutOrders.length > 1 && (
            <div className="rounded-2xl border border-blue-200 bg-blue-50/70 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="font-semibold text-blue-900">
                Multi-dealer checkout created {createdCheckoutOrders.length} orders:
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {createdCheckoutOrders.map((ord) => (
                  <button
                    key={ord.id}
                    type="button"
                    onClick={async () => {
                      setActiveOrder(ord);
                      const tr = await apiFetch<any>(`/api/v1/orders/${ord.id}/tracking`).catch(() => null);
                      if (tr) setTrackingDetail(tr);
                    }}
                    className={`rounded-lg px-2.5 py-1 font-semibold border ${
                      activeOrder.id === ord.id
                        ? "border-slate-900 bg-slate-900 text-white"
                        : "border-blue-200 bg-white text-blue-900 hover:bg-blue-50"
                    }`}
                  >
                    {ord.supplier_name || ord.order_code || ord.id.slice(0, 8)}
                  </button>
                ))}
                {onNavigateToOrders && (
                  <button
                    type="button"
                    onClick={() => onNavigateToOrders(activeOrder.id)}
                    className="rounded-lg bg-blue-600 px-2.5 py-1 font-semibold text-white hover:bg-blue-700"
                  >
                    View All in Orders
                  </button>
                )}
              </div>
            </div>
          )}
          <OrderTrackingCard
            order={trackingDetail?.order || activeOrder}
            paymentMode={paymentMode}
            customerPhone={contactPhone}
            onPayDemo={(ord) => setDemoPayOrder(ord)}
            supplier={trackingDetail?.supplier}
            onUpdated={async (upd) => {
              setActiveOrder(upd);
              setCreatedCheckoutOrders((prev) =>
                prev.map((x) => (x.id === upd.id ? upd : x))
              );
              setTrackingDetail((prev: any) => (prev ? { ...prev, order: upd } : { order: upd }));
              if (sessionId) await refreshSession(sessionId);
              await onRefreshCart?.();
              onOrderOrNotificationChange?.();
            }}
          />
          {onNavigateToOrders && (
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => onNavigateToOrders(activeOrder.id)}
                className="text-xs font-semibold text-blue-600 hover:underline"
              >
                Open persistent Order History &amp; Live Tracking →
              </button>
            </div>
          )}
        </div>
      )}

      {/* Checkout Modal */}
      {checkoutItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <form onSubmit={submitCheckoutOrder} className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-bold text-slate-900 text-base">Complete Order with {checkoutItem.name}</h3>
                  {paymentMode === "demo" ? (
                    <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800">
                      Demo mode
                    </span>
                  ) : (
                    <span className="inline-flex items-center rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-blue-800">
                      Cashfree Sandbox
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  {partRequest?.part_name || "Spare Part"} · Qty {checkoutItem.quantity}
                </p>
              </div>
              <button type="button" onClick={() => setCheckoutItem(null)}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>

            <div className="grid grid-cols-2 gap-2 text-xs">
              <button
                type="button"
                onClick={() => setCheckoutFulfilment("pickup")}
                className={`rounded-xl border p-3 text-left transition ${
                  checkoutFulfilment === "pickup" ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-slate-50"
                }`}
              >
                <div className="font-semibold flex items-center gap-1.5">
                  <Navigation className="h-3.5 w-3.5" /> Store Pickup
                </div>
                <div className={`text-[11px] mt-0.5 ${checkoutFulfilment === "pickup" ? "text-slate-300" : "text-slate-500"}`}>
                  No shipping fee · Collect at shop
                </div>
              </button>
              <button
                type="button"
                disabled={!checkoutItem.offers_delivery || checkoutItem.shipping_cost == null}
                onClick={() => {
                  setCheckoutFulfilment("courier");
                  if (checkoutPayment === "cash_on_pickup") setCheckoutPayment("full");
                }}
                className={`rounded-xl border p-3 text-left transition disabled:opacity-40 ${
                  checkoutFulfilment === "courier" ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-slate-50"
                }`}
              >
                <div className="font-semibold flex items-center gap-1.5">
                  <Truck className="h-3.5 w-3.5" /> Local Delivery
                </div>
                <div className={`text-[11px] mt-0.5 ${checkoutFulfilment === "courier" ? "text-slate-300" : "text-slate-500"}`}>
                  {checkoutItem.shipping_cost != null ? `Fee ₹${checkoutItem.shipping_cost}` : "Delivery quote required"}
                </div>
              </button>
            </div>

            {checkoutFulfilment === "pickup" ? (
              <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs space-y-2">
                <div>
                  <span className="font-semibold text-slate-700">Shop Address:</span>{" "}
                  {checkoutItem.address || "See map directions after confirmation"}
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Preferred Pickup Window</label>
                  <input
                    value={checkoutWindow}
                    onChange={(e) => setCheckoutWindow(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5"
                  />
                </div>
              </div>
            ) : (
              <div className="text-xs space-y-1">
                <label className="block font-semibold text-slate-700">Delivery Address *</label>
                <input
                  required
                  value={deliveryAddress}
                  onChange={(e) => setDeliveryAddress(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
            )}

            <div className="space-y-2 text-xs">
              <div className="font-semibold text-slate-700">Payment Method</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={() => setCheckoutPayment("full")}
                  className={`rounded-xl border p-2.5 text-left ${
                    checkoutPayment === "full" ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold" : "border-slate-200"
                  }`}
                >
                  <div>Full Online</div>
                  <div className="text-[11px] text-slate-500">
                    {paymentMode === "demo" ? "Demo Gateway 100%" : "Cashfree 100%"}
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => setCheckoutPayment("partial")}
                  className={`rounded-xl border p-2.5 text-left ${
                    checkoutPayment === "partial" ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold" : "border-slate-200"
                  }`}
                >
                  <div>Partial Advance</div>
                  <div className="text-[11px] text-slate-500">
                    {checkoutItem.partial_payment_pct || 20}% via {paymentMode === "demo" ? "Demo" : "Cashfree"}
                  </div>
                </button>
                {checkoutFulfilment === "pickup" && checkoutItem.accepts_cash_on_pickup && (
                  <button
                    type="button"
                    onClick={() => setCheckoutPayment("cash_on_pickup")}
                    className={`rounded-xl border p-2.5 text-left ${
                      checkoutPayment === "cash_on_pickup" ? "border-emerald-600 bg-emerald-50 text-emerald-900 font-semibold" : "border-slate-200"
                    }`}
                  >
                    <div>Cash on Pickup</div>
                    <div className="text-[11px] text-slate-500">Pay at counter</div>
                  </button>
                )}
              </div>
            </div>

            <div className="rounded-xl bg-slate-900 text-white p-3.5 text-xs flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-slate-400">Order Total</div>
                <div className="text-base font-bold tabular-nums">
                  ₹
                  {(
                    (checkoutItem.unit_price || 0) * checkoutItem.quantity +
                    (checkoutFulfilment === "courier" ? checkoutItem.shipping_cost || 0 : 0)
                  ).toLocaleString()}
                </div>
              </div>
              <button
                type="submit"
                disabled={loading}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
              >
                <CreditCard className="h-4 w-4" />
                {loading
                  ? "Placing Order..."
                  : checkoutPayment === "cash_on_pickup"
                    ? "Confirm Pickup Reservation"
                    : paymentMode === "demo"
                      ? "Proceed to Demo Checkout"
                      : "Place Order & Pay Next"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Demo Payment Modal (only when PAYMENT_MODE=demo) */}
      {demoPayOrder && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl space-y-4 border border-slate-200">
            <div className="flex items-start justify-between gap-2">
              <div className="space-y-1">
                <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800">
                  Demo mode
                </span>
                <h3 className="font-bold text-slate-900 text-base">
                  Simulated Payment — {demoPayOrder.order_code || `#${demoPayOrder.id.slice(0, 8)}`}
                </h3>
              </div>
              <button type="button" onClick={() => setDemoPayOrder(null)}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>

            <div className="rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 flex items-center gap-2 text-xs font-semibold text-amber-900">
              <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />
              <span>DEMO: no real money is charged</span>
            </div>

            <div className="rounded-xl bg-slate-50 border border-slate-200 p-4 space-y-1.5 text-xs">
              <div className="flex justify-between">
                <span className="text-slate-500">Supplier</span>
                <span className="font-semibold text-slate-900">{demoPayOrder.supplier_name || "Shop"}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Part</span>
                <span className="font-medium text-slate-800">
                  {demoPayOrder.part_name || "Spare Part"} (Qty {demoPayOrder.quantity})
                </span>
              </div>
              <div className="flex justify-between border-t border-slate-200 pt-2 mt-2 text-sm">
                <span className="font-semibold text-slate-700">Payable Now</span>
                <span className="font-bold text-slate-900 tabular-nums">
                  ₹{Number(demoPayOrder.payable_now_amount ?? demoPayOrder.total_amount).toLocaleString()}
                </span>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={handleDemoPayFail}
                disabled={demoPaying}
                className="flex-1 rounded-xl border border-red-200 bg-red-50 py-2.5 text-xs font-semibold text-red-700 hover:bg-red-100 disabled:opacity-50"
              >
                Fail
              </button>
              <button
                type="button"
                onClick={handleDemoPaySuccess}
                disabled={demoPaying}
                className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 py-2.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                <Check className="h-3.5 w-3.5" />
                {demoPaying ? "Processing..." : "Pay"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Shop Product Catalog Modal */}
      {catalogShop && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-3xl max-h-[90vh] flex flex-col rounded-2xl bg-white shadow-2xl overflow-hidden">
            <div className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-4 bg-slate-50">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="font-bold text-slate-900 text-base">{catalogShop.name} — Product Catalog</h3>
                  <VerifiedBadge
                    verified={Boolean(catalogShop.verified_supplier || catalogShop.verified)}
                    badge={catalogShop.verification_badge}
                    compact
                  />
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  {catalogShop.address || "Registered Dealership"} · Click any part for full details or purchase directly
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCatalogShop(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-200/70 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="px-5 py-3 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="h-3.5 w-3.5 text-slate-400 absolute left-3 top-2.5" />
                <input
                  value={catalogSearch}
                  onChange={(e) => setCatalogSearch(e.target.value)}
                  placeholder="Filter parts by name, part number, or brand..."
                  className="w-full rounded-xl border border-slate-200 pl-8 pr-3 py-1.5 text-xs outline-none focus:border-blue-500"
                />
              </div>
              <button
                type="button"
                onClick={() => {
                  const shop = catalogShop;
                  setCatalogShop(null);
                  openAskAvailabilityModal(shop);
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-700 hover:bg-blue-100"
              >
                <Send className="h-3 w-3" /> Part not listed? Ask Availability
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-2.5">
              {catalogLoading ? (
                <div className="py-10 text-center text-xs text-slate-500">Loading dealership catalog...</div>
              ) : (
                catalogProducts
                  .filter((p) => {
                    const q = catalogSearch.trim().toLowerCase();
                    if (!q) return true;
                    return `${p.part_name || ""} ${p.model_number || ""} ${p.manufacturer || ""} ${p.category || ""}`
                      .toLowerCase()
                      .includes(q);
                  })
                  .map((p, pIdx) => {
                    const pid = p.inventory_id || p.id || p.part_name;
                    const catalogSid = catalogShop.supplier_id || catalogShop.id || "";
                    const itemKey = `${catalogSid}::${p.inventory_id || p.id || `${p.part_name}::${pIdx}`}`;
                    const isItemChecked = selectedListedItems.some((x) => x.key === itemKey);
                    const inStock = p.quantity == null || Number(p.quantity) > 0;
                    const canPurchase = Boolean(p.inventory_id || p.id) && p.unit_price != null && Number(p.unit_price) > 0 && inStock;
                    return (
                      <div
                        key={pid}
                        onClick={() => openProductDetail(catalogShop, p)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            openProductDetail(catalogShop, p);
                          }
                        }}
                        className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3 hover:border-blue-300 hover:bg-blue-50/30 cursor-pointer transition ${
                          isItemChecked ? "border-blue-400 bg-blue-50/50" : "border-slate-200 bg-white"
                        }`}
                      >
                        <div className="flex items-center gap-3 min-w-0 flex-1">
                          <input
                            type="checkbox"
                            checked={isItemChecked}
                            onClick={(e) => e.stopPropagation()}
                            onChange={() => toggleListedItemForQuote(catalogShop, p, pIdx)}
                            className="h-4 w-4 shrink-0 rounded border-slate-300 text-blue-600"
                            title="Check item for multi-part Request Quotes"
                          />
                          {p.image_url ? (
                            <img
                              src={p.image_url}
                              alt={p.part_name}
                              onError={(e) => {
                                (e.currentTarget as HTMLImageElement).style.display = "none";
                              }}
                              className="h-12 w-12 rounded-xl object-cover border border-slate-200 shrink-0"
                            />
                          ) : (
                            <div className="h-12 w-12 rounded-xl bg-slate-100 text-slate-500 flex items-center justify-center shrink-0">
                              <Package className="h-5 w-5" />
                            </div>
                          )}
                          <div className="min-w-0">
                            <div className="font-bold text-sm text-slate-900 truncate">{p.part_name}</div>
                            <div className="text-xs text-slate-500 flex flex-wrap items-center gap-2">
                              {p.manufacturer && <span>{p.manufacturer}</span>}
                              {p.model_number && <span className="font-mono text-[11px]">{p.model_number}</span>}
                              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-700">
                                {p.condition || "new"}
                              </span>
                            </div>
                            <div className="text-[11px] mt-0.5">
                              <span className={inStock ? "text-emerald-700 font-semibold" : "text-red-600 font-semibold"}>
                                {p.quantity != null ? (p.quantity > 0 ? `${p.quantity} pcs available` : "Out of stock") : "In stock"}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-2 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <div className="text-right mr-2">
                            <div className="text-sm font-bold text-slate-900 tabular-nums">
                              {p.unit_price != null ? `₹${Number(p.unit_price).toLocaleString()}` : "Price on req."}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => openProductDetail(catalogShop, p)}
                            className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            Details
                          </button>
                          {canPurchase ? (
                            <>
                              <button
                                type="button"
                                onClick={() => handleAddToCart(catalogShop, p, 1)}
                                disabled={cartAdding}
                                className="inline-flex items-center gap-1 rounded-xl border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-xs font-semibold text-blue-700 hover:bg-blue-100"
                              >
                                <ShoppingCart className="h-3.5 w-3.5" /> Add
                              </button>
                              <button
                                type="button"
                                onClick={() => openDirectCheckout(catalogShop, p, 1)}
                                className="rounded-xl bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                              >
                                Buy Now
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                const shop = catalogShop;
                                setCatalogShop(null);
                                openAskAvailabilityModal(shop, p);
                              }}
                              className="rounded-xl bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
                            >
                              Ask Availability
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })
              )}
              {!catalogLoading && catalogProducts.length === 0 && (
                <div className="py-10 text-center text-xs text-slate-500">
                  No products listed in this dealership's digital catalog yet. Use Ask Availability to inquire directly.
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Individual Product Details Modal */}
      {selectedProduct && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3 min-w-0">
                {selectedProduct.item.image_url ? (
                  <img
                    src={selectedProduct.item.image_url}
                    alt={selectedProduct.item.part_name}
                    onError={(e) => {
                      (e.currentTarget as HTMLImageElement).style.display = "none";
                    }}
                    className="h-16 w-16 rounded-xl object-cover border border-slate-200 shrink-0"
                  />
                ) : (
                  <div className="h-16 w-16 rounded-xl bg-slate-100 text-slate-500 flex items-center justify-center shrink-0">
                    <Package className="h-7 w-7" />
                  </div>
                )}
                <div className="min-w-0">
                  <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-700">
                    {selectedProduct.item.condition || "new"} · {selectedProduct.item.category || "Spare Part"}
                  </span>
                  <h3 className="font-bold text-slate-900 text-base mt-1">{selectedProduct.item.part_name}</h3>
                  <div className="text-xs text-slate-500 mt-0.5">
                    {selectedProduct.item.manufacturer ? `${selectedProduct.item.manufacturer}` : ""}
                    {selectedProduct.item.manufacturer && selectedProduct.item.model_number ? " · " : ""}
                    {selectedProduct.item.model_number ? `Part # ${selectedProduct.item.model_number}` : ""}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedProduct(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-900 flex items-center gap-1.5">
                  <Store className="h-3.5 w-3.5 text-slate-500" /> {selectedProduct.shop.name}
                </span>
                <VerifiedBadge
                  verified={Boolean(selectedProduct.shop.verified_supplier || selectedProduct.shop.verified)}
                  badge={selectedProduct.shop.verification_badge}
                  compact
                />
              </div>
              {selectedProduct.shop.address && (
                <div className="text-slate-600">{selectedProduct.shop.address}</div>
              )}
              <div className="text-slate-500">
                Pickup: {selectedProduct.shop.pickup_window_text || "Mon–Sat, 9:30 AM – 7:00 PM"} ·{" "}
                {selectedProduct.shop.offers_delivery !== false
                  ? `Delivery available${selectedProduct.shop.default_delivery_fee ? ` (~₹${selectedProduct.shop.default_delivery_fee})` : ""}`
                  : "Store pickup only"}
              </div>
            </div>

            <div className="text-xs text-slate-700 leading-relaxed bg-white rounded-xl border border-slate-200 p-3">
              <div className="font-semibold text-slate-900 mb-1">Description</div>
              <p className="text-slate-600">
                {selectedProduct.item.description ||
                  `${selectedProduct.item.part_name}${selectedProduct.item.manufacturer ? ` by ${selectedProduct.item.manufacturer}` : ""} — genuine spare part listed by ${selectedProduct.shop.name}.`}
              </p>
            </div>

            <div className="grid grid-cols-2 gap-3 rounded-xl border border-slate-200 p-3.5 text-xs">
              <div>
                <div className="text-slate-500">Price</div>
                <div className="text-lg font-bold text-slate-900 tabular-nums">
                  {selectedProduct.item.unit_price != null
                    ? `₹${Number(selectedProduct.item.unit_price).toLocaleString()}`
                    : "Price on Request"}
                </div>
              </div>
              <div>
                <div className="text-slate-500">Availability &amp; Stock</div>
                <div
                  className={`text-sm font-bold mt-0.5 ${
                    selectedProduct.available ? "text-emerald-700" : "text-red-600"
                  }`}
                >
                  {selectedProduct.loadingDetail
                    ? "Checking live stock..."
                    : selectedProduct.available
                      ? selectedProduct.availableStock != null
                        ? `${selectedProduct.availableStock} pcs in stock`
                        : "In stock"
                      : "Out of stock"}
                </div>
              </div>
            </div>

            {selectedProduct.available &&
            selectedProduct.item.unit_price != null &&
            Number(selectedProduct.item.unit_price) > 0 &&
            (selectedProduct.item.inventory_id || selectedProduct.item.id) ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs">
                  <span className="font-semibold text-slate-700">Quantity</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setProductQty((q) => Math.max(1, q - 1))}
                      className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-50"
                    >
                      <Minus className="h-3.5 w-3.5" />
                    </button>
                    <input
                      type="number"
                      min={1}
                      max={selectedProduct.availableStock ?? 999}
                      value={productQty}
                      onChange={(e) => {
                        const raw = Math.max(1, Number(e.target.value) || 1);
                        const max = selectedProduct.availableStock ?? 999;
                        setProductQty(Math.min(max, raw));
                      }}
                      className="w-14 rounded-lg border border-slate-200 py-1 text-center font-bold text-slate-900"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        const max = selectedProduct.availableStock ?? 999;
                        setProductQty((q) => Math.min(max, q + 1));
                      }}
                      className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-50"
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs px-1">
                  <span className="text-slate-500">Subtotal ({productQty} pcs)</span>
                  <span className="text-base font-bold text-slate-900 tabular-nums">
                    ₹{(Number(selectedProduct.item.unit_price) * productQty).toLocaleString()}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <button
                    type="button"
                    disabled={cartAdding}
                    onClick={async () => {
                      await handleAddToCart(selectedProduct.shop, selectedProduct.item, productQty);
                      setSelectedProduct(null);
                    }}
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-900 bg-white py-2.5 text-xs font-semibold text-slate-900 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <ShoppingCart className="h-4 w-4" />
                    {cartAdding ? "Adding..." : "Add to Cart"}
                  </button>
                  <button
                    type="button"
                    onClick={() => openDirectCheckout(selectedProduct.shop, selectedProduct.item, productQty)}
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-slate-900 py-2.5 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    <CreditCard className="h-4 w-4" /> Buy Now
                  </button>
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 space-y-2.5 text-xs">
                <div className="text-amber-900 font-medium">
                  This part is currently unavailable for direct online checkout. Use Ask Availability to request live stock and pricing via WhatsApp.
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const { shop, item } = selectedProduct;
                    setSelectedProduct(null);
                    openAskAvailabilityModal(shop, item);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 font-semibold text-white hover:bg-blue-700"
                >
                  <Send className="h-3.5 w-3.5" /> Ask Availability on WhatsApp
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Direct Product Buy Now Checkout Modal */}
      {directCheckout && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <form
            onSubmit={submitDirectPurchase}
            className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-white p-6 shadow-2xl space-y-4"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-bold text-slate-900 text-base">
                    Buy Now — {directCheckout.shop.name}
                  </h3>
                  {paymentMode === "demo" ? (
                    <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800">
                      Demo mode
                    </span>
                  ) : (
                    <span className="inline-flex items-center rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-blue-800">
                      Cashfree Sandbox
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  {directCheckout.item.part_name} · ₹{Number(directCheckout.item.unit_price || 0).toLocaleString()} each
                </p>
              </div>
              <button type="button" onClick={() => setDirectCheckout(null)}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2 text-xs">
              <span className="font-semibold text-slate-700">Quantity</span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setDirectCheckout((prev) =>
                      prev ? { ...prev, quantity: Math.max(1, prev.quantity - 1) } : prev
                    )
                  }
                  className="rounded-lg border border-slate-200 p-1 hover:bg-slate-50"
                >
                  <Minus className="h-3.5 w-3.5" />
                </button>
                <span className="w-8 text-center font-bold">{directCheckout.quantity}</span>
                <button
                  type="button"
                  onClick={() =>
                    setDirectCheckout((prev) => {
                      if (!prev) return prev;
                      const max = prev.item.quantity != null ? Number(prev.item.quantity) : 999;
                      return { ...prev, quantity: Math.min(max, prev.quantity + 1) };
                    })
                  }
                  className="rounded-lg border border-slate-200 p-1 hover:bg-slate-50"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Your Name / Company</label>
                <input
                  value={directCheckout.customerName}
                  onChange={(e) =>
                    setDirectCheckout((prev) => (prev ? { ...prev, customerName: e.target.value } : prev))
                  }
                  className="w-full rounded-xl border border-slate-200 px-3 py-2"
                />
              </div>
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Contact Phone *</label>
                <input
                  required
                  value={directCheckout.customerPhone}
                  onChange={(e) =>
                    setDirectCheckout((prev) => (prev ? { ...prev, customerPhone: e.target.value } : prev))
                  }
                  placeholder="98XXXXXXXX"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 text-xs">
              <button
                type="button"
                onClick={() =>
                  setDirectCheckout((prev) => (prev ? { ...prev, fulfilment: "pickup" } : prev))
                }
                className={`rounded-xl border p-3 text-left transition ${
                  directCheckout.fulfilment === "pickup"
                    ? "border-slate-900 bg-slate-900 text-white"
                    : "border-slate-200 bg-slate-50"
                }`}
              >
                <div className="font-semibold flex items-center gap-1.5">
                  <Navigation className="h-3.5 w-3.5" /> Store Pickup
                </div>
                <div
                  className={`text-[11px] mt-0.5 ${
                    directCheckout.fulfilment === "pickup" ? "text-slate-300" : "text-slate-500"
                  }`}
                >
                  ₹0 shipping · Collect at shop
                </div>
              </button>
              <button
                type="button"
                disabled={directCheckout.shop.offers_delivery === false}
                onClick={() =>
                  setDirectCheckout((prev) =>
                    prev
                      ? {
                          ...prev,
                          fulfilment: "courier",
                          payment: prev.payment === "cash_on_pickup" ? "full" : prev.payment,
                        }
                      : prev
                  )
                }
                className={`rounded-xl border p-3 text-left transition disabled:opacity-40 ${
                  directCheckout.fulfilment === "courier"
                    ? "border-slate-900 bg-slate-900 text-white"
                    : "border-slate-200 bg-slate-50"
                }`}
              >
                <div className="font-semibold flex items-center gap-1.5">
                  <Truck className="h-3.5 w-3.5" /> Local Delivery
                </div>
                <div
                  className={`text-[11px] mt-0.5 ${
                    directCheckout.fulfilment === "courier" ? "text-slate-300" : "text-slate-500"
                  }`}
                >
                  Fee ₹{Number(directCheckout.shop.default_delivery_fee || 0).toLocaleString()}
                </div>
              </button>
            </div>

            {directCheckout.fulfilment === "pickup" ? (
              <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs space-y-2">
                <div>
                  <span className="font-semibold text-slate-700">Shop Address:</span>{" "}
                  {directCheckout.shop.address || "Verified dealership pickup counter"}
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Preferred Pickup Window</label>
                  <input
                    value={directCheckout.windowText}
                    onChange={(e) =>
                      setDirectCheckout((prev) => (prev ? { ...prev, windowText: e.target.value } : prev))
                    }
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5"
                  />
                </div>
              </div>
            ) : (
              <div className="text-xs space-y-1">
                <label className="block font-semibold text-slate-700">Delivery Address *</label>
                <input
                  required
                  value={directCheckout.address}
                  onChange={(e) =>
                    setDirectCheckout((prev) => (prev ? { ...prev, address: e.target.value } : prev))
                  }
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
            )}

            <div className="space-y-2 text-xs">
              <div className="font-semibold text-slate-700">Payment Method</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setDirectCheckout((prev) => (prev ? { ...prev, payment: "full" } : prev))
                  }
                  className={`rounded-xl border p-2.5 text-left ${
                    directCheckout.payment === "full"
                      ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold"
                      : "border-slate-200"
                  }`}
                >
                  <div>Full Online</div>
                  <div className="text-[11px] text-slate-500">
                    {paymentMode === "demo" ? "Demo 100%" : "Cashfree 100%"}
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setDirectCheckout((prev) => (prev ? { ...prev, payment: "partial" } : prev))
                  }
                  className={`rounded-xl border p-2.5 text-left ${
                    directCheckout.payment === "partial"
                      ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold"
                      : "border-slate-200"
                  }`}
                >
                  <div>Partial Advance</div>
                  <div className="text-[11px] text-slate-500">
                    {directCheckout.shop.partial_payment_pct || 20}% online
                  </div>
                </button>
                {directCheckout.fulfilment === "pickup" && directCheckout.shop.accepts_cash_on_pickup && (
                  <button
                    type="button"
                    onClick={() =>
                      setDirectCheckout((prev) => (prev ? { ...prev, payment: "cash_on_pickup" } : prev))
                    }
                    className={`rounded-xl border p-2.5 text-left ${
                      directCheckout.payment === "cash_on_pickup"
                        ? "border-emerald-600 bg-emerald-50 text-emerald-900 font-semibold"
                        : "border-slate-200"
                    }`}
                  >
                    <div>Cash on Pickup</div>
                    <div className="text-[11px] text-slate-500">Pay at counter</div>
                  </button>
                )}
              </div>
            </div>

            <div className="rounded-xl bg-slate-900 text-white p-3.5 text-xs flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-slate-400">Backend-Validated Total</div>
                <div className="text-base font-bold tabular-nums">
                  ₹
                  {(
                    Number(directCheckout.item.unit_price || 0) * directCheckout.quantity +
                    (directCheckout.fulfilment === "courier"
                      ? Number(directCheckout.shop.default_delivery_fee || 0)
                      : 0)
                  ).toLocaleString()}
                </div>
              </div>
              <button
                type="submit"
                disabled={loading}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
              >
                <CreditCard className="h-4 w-4" />
                {loading
                  ? "Placing Order..."
                  : directCheckout.payment === "cash_on_pickup"
                    ? "Confirm Pickup Order"
                    : paymentMode === "demo"
                      ? "Proceed to Demo Pay"
                      : "Place Order & Pay via Cashfree"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Ask Availability Modal (Separate Inquiry + WhatsApp Workflow) */}
      {askTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-white p-5 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="font-bold text-slate-900">Ask Availability — {askTarget.name}</h3>
                <p className="text-[11px] text-slate-500">
                  For unavailable or unlisted spare parts. Saves inquiry in backend before opening WhatsApp.
                </p>
              </div>
              <button
                onClick={() => {
                  setAskTarget(null);
                  setAskResult(null);
                }}
              >
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>

            {askResult ? (
              <div className="space-y-3 text-xs">
                <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-emerald-900 space-y-1">
                  <div className="font-bold flex items-center gap-1.5">
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                    Inquiry Saved (ID: {askResult.alert.id.slice(0, 8)})
                  </div>
                  <div>
                    Recorded in Purzaping database and sent to {askTarget.name}&apos;s Quote Requests section.
                  </div>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                  <div className="font-semibold text-slate-700">Generated WhatsApp Message Preview</div>
                  <pre className="whitespace-pre-wrap font-sans text-xs text-slate-800 leading-relaxed">
                    {askResult.whatsapp_message}
                  </pre>
                </div>

                <div className="rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-[11px] text-amber-900">
                  Clicking Open WhatsApp Web opens your WhatsApp client with this prefilled message. WhatsApp delivery is not marked confirmed automatically; your inquiry remains tracked in Orders → Inquiries.
                </div>

                <div className="flex flex-wrap justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setAskTarget(null);
                      setAskResult(null);
                    }}
                    className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700"
                  >
                    Done
                  </button>
                  {askResult.whatsapp_link ? (
                    <a
                      href={askResult.whatsapp_link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
                    >
                      <MessageCircle className="h-4 w-4" /> Open WhatsApp Web
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  ) : (
                    <span className="inline-flex items-center rounded-xl bg-slate-100 px-3 py-2 text-xs text-slate-600">
                      Dealer WhatsApp number unavailable — inquiry saved in dealer dashboard.
                    </span>
                  )}
                </div>
              </div>
            ) : (
              <>
                <div className="space-y-3 text-xs">
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">Product / Part Name *</label>
                    <input
                      value={askPartName}
                      onChange={(e) => setAskPartName(e.target.value)}
                      placeholder="e.g. Car Front Brake Pad Set"
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                    />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    <div className="sm:col-span-2">
                      <label className="block font-semibold text-slate-700 mb-1">
                        Part Details / Vehicle / Model
                      </label>
                      <input
                        value={askProductDetails}
                        onChange={(e) => setAskProductDetails(e.target.value)}
                        placeholder="Part no., OEM/brand, year, condition"
                        className="w-full rounded-xl border border-slate-200 px-3 py-2"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Required Qty *</label>
                      <input
                        type="number"
                        min={1}
                        value={askQuantity}
                        onChange={(e) => setAskQuantity(Math.max(1, Number(e.target.value) || 1))}
                        className="w-full rounded-xl border border-slate-200 px-3 py-2"
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Customer / Company Name</label>
                      <input
                        value={askCustomerName}
                        onChange={(e) => setAskCustomerName(e.target.value)}
                        placeholder="Your name or business"
                        className="w-full rounded-xl border border-slate-200 px-3 py-2"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Customer Contact Phone</label>
                      <input
                        value={askCustomerPhone}
                        onChange={(e) => setAskCustomerPhone(e.target.value)}
                        placeholder="Mobile / WhatsApp number"
                        className="w-full rounded-xl border border-slate-200 px-3 py-2"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">Customer Message / Note</label>
                    <textarea
                      rows={2}
                      value={askNote}
                      onChange={(e) => setAskNote(e.target.value)}
                      placeholder="Need today if available. Please confirm condition and pickup window."
                      className="w-full rounded-xl border border-slate-200 px-3 py-2"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-600 mb-1">WhatsApp Delivery Method</label>
                    <select
                      value={askChannel}
                      onChange={(e) => setAskChannel(e.target.value as any)}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 bg-white text-xs"
                    >
                      <option value="click_to_chat">Save Inquiry &amp; Open WhatsApp Web (Prefilled)</option>
                      <option value="auto">Official WhatsApp Business + In-App Alert + Web Link</option>
                    </select>
                  </div>
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={askDelivery} onChange={(e) => setAskDelivery(e.target.checked)} />
                    <span>Also ask for delivery fee &amp; ETA along with pickup availability</span>
                  </label>
                </div>
                <div className="flex justify-end gap-2">
                  <button
                    onClick={() => {
                      setAskTarget(null);
                      setAskResult(null);
                    }}
                    className="rounded-xl border px-4 py-2 text-xs"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={confirmAskShop}
                    disabled={loading}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                  >
                    <Check className="h-3.5 w-3.5" />
                    {loading ? "Saving Inquiry..." : "Save Inquiry & Generate WhatsApp"}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Chat Drawer */}
      {chatSupplier && (
        <div className="fixed inset-y-0 right-0 z-50 w-full max-w-md bg-white shadow-2xl border-l border-slate-200 flex flex-col">
          <div className="flex items-center justify-between border-b px-4 py-3 bg-slate-50">
            <div>
              <div className="font-bold text-sm text-slate-900">{chatSupplier.name}</div>
              <div className="text-xs text-slate-500">{chatSupplier.phone || "Direct chat"}</div>
            </div>
            <button onClick={() => setChatSupplier(null)}>
              <X className="h-4 w-4 text-slate-500" />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-4 space-y-2.5 bg-slate-50/50">
            {(commStatus?.suppliers?.find((x: any) => x.supplier_id === (chatSupplier.supplier_id || chatSupplier.id))?.messages || []).map(
              (m: any) => (
                <div
                  key={m.id}
                  className={`max-w-[85%] rounded-xl px-3 py-2 text-xs ${
                    m.direction === "out" ? "ml-auto bg-blue-600 text-white" : "bg-white border border-slate-200 text-slate-800"
                  }`}
                >
                  <div className="whitespace-pre-wrap">{m.body}</div>
                  <div className="mt-1 text-[10px] opacity-75">{m.status}</div>
                </div>
              )
            )}
          </div>
          <form onSubmit={sendChat} className="border-t p-3 flex gap-2 bg-white">
            <input
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              placeholder="Ask about price, condition, or pickup..."
              className="flex-1 rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <button type="submit" className="rounded-xl bg-blue-600 px-4 text-xs font-semibold text-white">
              Send
            </button>
          </form>
        </div>
      )}

      {/* Manual Reply Quote Modal */}
      {manualQuoteFor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-5 space-y-3 shadow-xl">
            <h3 className="font-bold text-sm text-slate-900">Record Shop Reply Quote</h3>
            <textarea
              rows={3}
              value={manualQuoteText}
              onChange={(e) => setManualQuoteText(e.target.value)}
              placeholder="e.g. In stock. Bosch brake pad new, Rs 1450 each, shipping Rs 120, delivery 1 day"
              className="w-full rounded-xl border border-slate-200 p-2.5 text-sm"
            />
            <div className="flex justify-end gap-2">
              <button onClick={() => setManualQuoteFor(null)} className="rounded-xl border px-3 py-1.5 text-xs">
                Cancel
              </button>
              <button
                onClick={() => submitManualQuote(manualQuoteFor)}
                className="rounded-xl bg-blue-600 px-4 py-1.5 text-xs font-semibold text-white"
              >
                Save Quote
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Review Modal */}
      {reviewTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <form onSubmit={submitReview} className="w-full max-w-md rounded-2xl bg-white p-5 space-y-3 text-sm shadow-xl">
            <h3 className="font-bold text-slate-900">Rate {reviewTarget.name}</h3>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div>
                <label className="block text-slate-600 mb-1">Overall Rating (1-5)</label>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={revRating}
                  onChange={(e) => setRevRating(Number(e.target.value))}
                  className="w-full rounded-xl border px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Stock Accuracy (1-5)</label>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={revAccuracy}
                  onChange={(e) => setRevAccuracy(Number(e.target.value))}
                  className="w-full rounded-xl border px-3 py-2"
                />
              </div>
            </div>
            <textarea
              rows={2}
              value={revComment}
              onChange={(e) => setRevComment(e.target.value)}
              placeholder="Share feedback on stock accuracy, pricing, pickup/delivery..."
              className="w-full rounded-xl border p-2.5 text-sm"
            />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setReviewTarget(null)} className="rounded-xl border px-3 py-1.5 text-xs">
                Cancel
              </button>
              <button
                type="submit"
                className="inline-flex items-center gap-1 rounded-xl bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white"
              >
                <CheckCircle2 className="h-3.5 w-3.5" /> Submit Review
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
