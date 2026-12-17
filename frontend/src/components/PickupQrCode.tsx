import React, { useEffect, useState } from "react";
import QRCode from "qrcode";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  ExternalLink,
  MapPin,
  MessageCircle,
  Navigation,
  Package,
  Phone,
  RefreshCw,
  ShieldCheck,
  Truck,
  XCircle,
} from "lucide-react";
import { apiFetch } from "../api";
import { OrderRecord, TrackingStageEntry } from "../types";

declare global {
  interface Window {
    Cashfree?: (opts: { mode: "sandbox" | "production" }) => {
      checkout: (opts: { paymentSessionId: string; redirectTarget?: string }) => Promise<any>;
    };
  }
}

let sdkLoadPromise: Promise<boolean> | null = null;

export async function loadCashfreeSdk(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (window.Cashfree) return true;
  if (sdkLoadPromise) return sdkLoadPromise;

  sdkLoadPromise = new Promise((resolve) => {
    const existing = document.getElementById("cashfree-sdk-v3") as HTMLScriptElement | null;
    if (existing) {
      if (window.Cashfree) {
        resolve(true);
        return;
      }
      existing.addEventListener("load", () => resolve(Boolean(window.Cashfree)), { once: true });
      existing.addEventListener("error", () => {
        sdkLoadPromise = null;
        resolve(false);
      }, { once: true });
      return;
    }
    const s = document.createElement("script");
    s.id = "cashfree-sdk-v3";
    s.src = "https://sdk.cashfree.com/js/v3/cashfree.js";
    s.async = true;
    s.onload = () => resolve(Boolean(window.Cashfree));
    s.onerror = () => {
      sdkLoadPromise = null;
      resolve(false);
    };
    document.head.appendChild(s);
  });

  return sdkLoadPromise;
}

export const VerifiedBadge: React.FC<{
  verified?: boolean;
  badge?: string | null;
  compact?: boolean;
}> = ({ verified, badge, compact = false }) => {
  if (!verified) return null;
  const label = badge || "Verified Shop";
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 font-semibold text-emerald-800 ${
        compact ? "px-2 py-0.5 text-[10px]" : "px-2.5 py-0.5 text-[11px]"
      }`}
    >
      <ShieldCheck className={compact ? "h-3 w-3 text-emerald-600" : "h-3.5 w-3.5 text-emerald-600"} />
      {label}
    </span>
  );
};

export const PickupQrCode: React.FC<{ value: string; size?: number }> = ({ value, size = 124 }) => {
  const [svgMarkup, setSvgMarkup] = useState<string>("");

  useEffect(() => {
    let active = true;
    QRCode.toString(value, { type: "svg", margin: 1, width: size, color: { dark: "#111827", light: "#FFFFFF" } })
      .then((svg) => {
        if (active) setSvgMarkup(svg);
      })
      .catch(() => {
        if (active) setSvgMarkup("");
      });
    return () => {
      active = false;
    };
  }, [value, size]);

  if (!svgMarkup) {
    return (
      <div
        style={{ width: size, height: size }}
        className="flex items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-[10px] font-mono text-slate-500"
      >
        QR
      </div>
    );
  }

  return (
    <div
      className="inline-block rounded-xl border border-slate-200 bg-white p-2 shadow-xs"
      dangerouslySetInnerHTML={{ __html: svgMarkup }}
    />
  );
};

const CANONICAL_STAGES = [
  { key: "order_placed", label: "Order Placed" },
  { key: "payment_confirmed", label: "Payment Confirmed" },
  { key: "accepted", label: "Order Accepted" },
  { key: "processing", label: "Processing" },
  { key: "fulfillment", label: "Shipped / Ready" },
  { key: "completed", label: "Delivered" },
];

function stageIndex(stage?: string, isPaidOrConfirmed?: boolean): number {
  if (stage === "completed") return 5;
  if (stage === "ready_for_pickup" || stage === "out_for_delivery") return 4;
  if (stage === "processing") return 3;
  if (stage === "accepted") return 2;
  if (stage === "payment_confirmed") return 1;
  if (stage === "order_placed") return isPaidOrConfirmed ? 1 : 0;
  return isPaidOrConfirmed ? 1 : 0;
}

export function buildWhatsappLink(phone?: string | null, text?: string): string | null {
  if (!phone) return null;
  const digits = phone.replace(/\D/g, "");
  const norm = digits.length === 10 ? `91${digits}` : digits.length === 11 && digits.startsWith("0") ? `91${digits.slice(1)}` : digits;
  if (norm.length < 10) return null;
  const q = text ? `?text=${encodeURIComponent(text)}` : "";
  return `https://wa.me/${norm}${q}`;
}

export const OrderTrackingCard: React.FC<{
  order: OrderRecord;
  paymentMode?: "demo" | "cashfree_sandbox";
  customerPhone?: string;
  onPayDemo?: (order: OrderRecord) => void;
  supplier?: {
    name?: string;
    phone?: string | null;
    address?: string | null;
    tel_url?: string | null;
    whatsapp_link?: string | null;
    maps_url?: string | null;
    navigation_url?: string | null;
    verified_supplier?: boolean;
    verification_badge?: string | null;
  } | null;
  onUpdated?: (updatedOrder: OrderRecord) => void;
  onRefresh?: () => void;
}> = ({ order, paymentMode, customerPhone, onPayDemo, supplier, onUpdated, onRefresh }) => {
  const [cancelling, setCancelling] = useState(false);
  const [cancelMsg, setCancelMsg] = useState<string | null>(null);
  const [cfPaying, setCfPaying] = useState(false);
  const [cfVerifying, setCfVerifying] = useState(false);
  const [cfSessionInfo, setCfSessionInfo] = useState<{
    cf_order_id?: string;
    payment_session_id?: string;
    order_amount?: number;
    sandbox?: boolean;
  } | null>(null);
  const [cfFeedback, setCfFeedback] = useState<{
    status: "SUCCESS" | "FAILED" | "PENDING";
    message: string;
  } | null>(null);
  const cfActionLockRef = React.useRef(false);

  useEffect(() => {
    setCfSessionInfo(null);
    setCfFeedback(null);
  }, [order.id]);

  const stage = order.tracking_stage || "order_placed";
  const isCancelled = order.status === "cancelled" || stage === "cancelled";
  const timeline: TrackingStageEntry[] = order.status_timeline || [];
  const isDemoMode =
    paymentMode === "demo" || timeline.some((ev) => ev.actor === "demo_gateway");
  const isCashOnPickup = order.payment_mode === "cash_on_pickup";
  const isOnlinePaid =
    !isCancelled &&
    !isCashOnPickup &&
    (["paid", "ready_for_pickup", "out_for_delivery", "shipped", "delivered", "completed"].includes(order.status) ||
      order.payment_status === "paid" ||
      order.payment_status === "partial_paid" ||
      (order.status === "partial_paid" && Number(order.paid_amount || 0) > 0));
  const activeIdx = stageIndex(stage, isOnlinePaid || isCashOnPickup);
  const awaitingOnlinePayment =
    !isCancelled &&
    !isCashOnPickup &&
    !isOnlinePaid &&
    (order.status === "awaiting_payment_details" ||
      order.status === "awaiting_payment" ||
      order.status === "payment_claimed");

  const canDemoPay = isDemoMode && Boolean(onPayDemo) && awaitingOnlinePayment;
  const canCashfreePay = !isDemoMode && awaitingOnlinePayment;

  const paymentStatusLabel: "SUCCESS" | "FAILED" | "CANCELLED" | "PENDING" | "CASH ON PICKUP" = isCancelled
    ? "CANCELLED"
    : isCashOnPickup
      ? Number(order.paid_amount || 0) > 0 || order.status === "paid" || order.status === "completed" || order.status === "delivered"
        ? "SUCCESS"
        : "CASH ON PICKUP"
      : isOnlinePaid
        ? "SUCCESS"
        : cfFeedback?.status === "FAILED" || order.payment_status === "failed"
          ? "FAILED"
          : order.payment_status === "cancelled"
            ? "CANCELLED"
            : "PENDING";

  const paymentBadgeClass =
    paymentStatusLabel === "SUCCESS"
      ? "border-emerald-200 bg-emerald-50 text-emerald-800"
      : paymentStatusLabel === "FAILED" || paymentStatusLabel === "CANCELLED"
        ? "border-red-200 bg-red-50 text-red-700"
        : paymentStatusLabel === "CASH ON PICKUP"
          ? "border-slate-200 bg-slate-100 text-slate-700"
          : "border-amber-200 bg-amber-50 text-amber-800";

  const verifyCashfreeWithBackend = async (sdkNotice?: string | null) => {
    const useCheckoutBatch = Boolean(order.checkout_id && !order.id.startsWith("chk_"));
    const verifyEndpoint = useCheckoutBatch
      ? `/api/v1/checkout/${encodeURIComponent(order.checkout_id!)}/cashfree/verify-status`
      : `/api/v1/orders/${order.id}/cashfree/verify-status`;
    const verifyRes = await apiFetch<{
      status: string;
      cf_order_status?: string;
      payment_attempt_status?: string;
      order_status?: string;
      paid_amount?: number;
      balance_due?: number;
      idempotent_replay?: boolean;
    }>(verifyEndpoint, { method: "POST" });

    const tr = await apiFetch<{ order?: OrderRecord }>(`/api/v1/orders/${order.id}/tracking`).catch(() => null);
    if (tr?.order) {
      onUpdated?.(tr.order);
    }

    if (verifyRes.status === "ok") {
      const paidAmt = tr?.order?.paid_amount ?? verifyRes.paid_amount ?? order.total_amount;
      setCfFeedback({
        status: "SUCCESS",
        message: `Payment verified by Cashfree (${verifyRes.cf_order_status || "PAID"}). Paid ₹${Number(paidAmt).toLocaleString()}.`,
      });
    } else if (verifyRes.status === "failed") {
      setCfFeedback({
        status: "FAILED",
        message: `Payment did not complete (${verifyRes.payment_attempt_status || verifyRes.cf_order_status || "FAILED"}). Please retry Pay Now.`,
      });
    } else {
      setCfFeedback({
        status: "PENDING",
        message: sdkNotice
          ? `Checkout interrupted (${sdkNotice}). Verified Cashfree status: PENDING (${verifyRes.cf_order_status || "ACTIVE"}). Click Pay Now to retry or Verify Status to re-check.`
          : `Cashfree backend status is PENDING (${verifyRes.cf_order_status || "ACTIVE"}). Complete payment or click Verify Status again.`,
      });
    }
  };

  const handleCashfreePayNow = async () => {
    if (cfActionLockRef.current || !canCashfreePay) return;
    cfActionLockRef.current = true;
    setCfPaying(true);
    setCfFeedback(null);
    try {
      const phone = (customerPhone || "9000011111").replace(/\D/g, "").slice(-10) || "9000011111";
      const useCheckoutBatch = Boolean(order.checkout_id && !order.id.startsWith("chk_"));
      const sessionEndpoint = useCheckoutBatch
        ? `/api/v1/checkout/${encodeURIComponent(order.checkout_id!)}/cashfree/session`
        : `/api/v1/orders/${order.id}/cashfree/session`;
      const returnUrl =
        typeof window !== "undefined" && window.location.origin.startsWith("http")
          ? useCheckoutBatch
            ? `${window.location.origin}/?checkout_id=${encodeURIComponent(order.checkout_id!)}`
            : `${window.location.origin}/?order_id=${encodeURIComponent(order.id)}`
          : undefined;
      const cfSess = await apiFetch<{
        cf_order_id?: string;
        order_id: string;
        payment_session_id: string;
        order_amount?: number;
        sandbox?: boolean;
      }>(sessionEndpoint, {
        method: "POST",
        body: JSON.stringify({
          customer_phone: phone,
          return_url: returnUrl,
        }),
      });
      setCfSessionInfo({
        cf_order_id: cfSess.cf_order_id,
        payment_session_id: cfSess.payment_session_id,
        order_amount: cfSess.order_amount,
        sandbox: cfSess.sandbox,
      });

      if (!cfSess.payment_session_id) {
        setCfFeedback({
          status: "FAILED",
          message: "Payment session ID missing from Cashfree backend response.",
        });
        return;
      }

      const sdkLoaded = await loadCashfreeSdk();
      if (!sdkLoaded || !window.Cashfree) {
        setCfFeedback({
          status: "FAILED",
          message: "Unable to load Cashfree Sandbox SDK. Please check network access and retry.",
        });
        return;
      }

      const cashfree = window.Cashfree({ mode: cfSess.sandbox !== false ? "sandbox" : "production" });
      let sdkNotice: string | null = null;
      try {
        const checkoutResult = await cashfree.checkout({
          paymentSessionId: cfSess.payment_session_id,
          redirectTarget: "_modal",
        });
        if (checkoutResult?.error?.message) {
          sdkNotice = checkoutResult.error.message;
        }
      } catch (sdkErr: any) {
        sdkNotice = sdkErr?.message || "Cashfree modal closed";
      }

      setCfVerifying(true);
      await verifyCashfreeWithBackend(sdkNotice);
    } catch (err: any) {
      setCfFeedback({
        status: "FAILED",
        message: err?.message || "Unable to initiate Cashfree Sandbox payment.",
      });
    } finally {
      setCfPaying(false);
      setCfVerifying(false);
      cfActionLockRef.current = false;
    }
  };

  const handleVerifyStatusOnly = async () => {
    if (cfActionLockRef.current) return;
    cfActionLockRef.current = true;
    setCfVerifying(true);
    try {
      await verifyCashfreeWithBackend(null);
    } catch (err: any) {
      setCfFeedback({
        status: "FAILED",
        message: err?.message || "Unable to verify payment status with Cashfree backend.",
      });
    } finally {
      setCfVerifying(false);
      cfActionLockRef.current = false;
    }
  };

  const shopName = supplier?.name || order.supplier_name || "Shop";
  const shopPhone = supplier?.phone || order.supplier_phone;
  const shopAddress = supplier?.address || order.supplier_address;
  const telUrl = supplier?.tel_url || (shopPhone ? `tel:${shopPhone.replace(/\s+/g, "")}` : null);
  const waLink =
    supplier?.whatsapp_link ||
    buildWhatsappLink(shopPhone, `Hi ${shopName}, checking on order ${order.order_code || order.id.slice(0, 8)} (${order.part_name || "parts"}).`);

  const handleCancel = async () => {
    if (!window.confirm("Cancel this order according to the shop's cancellation policy?")) return;
    setCancelling(true);
    setCancelMsg(null);
    try {
      const res = await apiFetch<{ order: OrderRecord }>(`/api/v1/orders/${order.id}/cancel`, {
        method: "POST",
        body: JSON.stringify({ reason: "Cancelled by customer" }),
      });
      setCancelMsg(
        res.order.refund_amount && res.order.refund_amount > 0
          ? `Order cancelled. Refund of ₹${res.order.refund_amount.toLocaleString()} (${res.order.refund_status}).`
          : "Order cancelled."
      );
      onUpdated?.(res.order);
    } catch (err: any) {
      setCancelMsg(err.message || "Unable to cancel order");
    } finally {
      setCancelling(false);
    }
  };

  const canCancel = !isCancelled && order.status !== "delivered" && order.status !== "completed" && stage !== "completed";
  const qrPayload = `PARTFINDER|${order.order_code || order.id.slice(0, 8)}|${order.pickup_code || "PICKUP"}|${order.id}`;

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-base font-bold text-slate-900">
              Order {order.order_code || `#${order.id.slice(0, 8)}`}
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                isCancelled
                  ? "bg-red-100 text-red-700"
                  : stage === "completed" || order.status === "delivered"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-blue-100 text-blue-800"
              }`}
            >
              {order.status.replace(/_/g, " ")}
            </span>
            <VerifiedBadge verified={supplier?.verified_supplier} badge={supplier?.verification_badge} compact />
            {isDemoMode ? (
              <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800">
                Demo mode
              </span>
            ) : !isCashOnPickup ? (
              <span className="inline-flex items-center rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-blue-800">
                Cashfree Sandbox
              </span>
            ) : null}
          </div>
          <p className="text-xs text-slate-600">
            {order.part_name || "Spare Part"} {order.model_number ? `(${order.model_number})` : ""} · Qty {order.quantity} ·{" "}
            <span className="font-semibold text-slate-900">
              {order.currency || "INR"} {Number(order.total_amount).toLocaleString()}
            </span>
            {Number(order.balance_due || 0) > 0 && (
              <span className="ml-2 text-amber-700 font-medium">
                (Balance due at {order.fulfilment_type === "pickup" ? "pickup" : "delivery"}: ₹{Number(order.balance_due).toLocaleString()})
              </span>
            )}
          </p>
          <p className="text-xs text-slate-500">
            <strong className="text-slate-700">{shopName}</strong>
            {shopAddress ? ` · ${shopAddress}` : ""}
            {order.fulfilment_type === "pickup" && order.pickup_window ? ` · Pickup Window: ${order.pickup_window}` : ""}
            {order.fulfilment_type !== "pickup" && order.delivery_address ? ` · Deliver to: ${order.delivery_address}` : ""}
            {order.created_at ? ` · Ordered ${new Date(order.created_at).toLocaleString()}` : ""}
          </p>
          {order.items && order.items.length > 1 && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {order.items.map((it, idx) => (
                <span key={idx} className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-700">
                  {it.quantity}x {it.part_name} (₹{Number(it.line_total).toLocaleString()})
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center gap-3">
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
              title="Refresh tracking status"
            >
              <RefreshCw className="h-3 w-3" /> Refresh
            </button>
          )}
          {order.pickup_code && (
            <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-2.5">
              <PickupQrCode value={qrPayload} size={74} />
              <div className="text-xs">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                  {order.fulfilment_type === "pickup" ? "Pickup Code" : "Order Code"}
                </div>
                <div className="mt-0.5 font-mono text-sm font-bold tracking-wider text-slate-900">
                  {order.pickup_code}
                </div>
                <div className="text-[10px] text-slate-500 mt-0.5">Show at counter</div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 6-Stage Progress Bar */}
      {!isCancelled && (
        <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
          {CANONICAL_STAGES.map((st, idx) => {
            const done = idx <= activeIdx;
            const dynamicLabel =
              st.key === "payment_confirmed" && isCashOnPickup && paymentStatusLabel !== "SUCCESS"
                ? "Cash on Pickup"
                : st.key === "fulfillment"
                  ? order.fulfilment_type === "pickup"
                    ? "Ready for Pickup"
                    : "Shipped"
                  : st.label;
            return (
              <div key={st.key} className="space-y-1.5">
                <div className={`h-1.5 rounded-full transition-colors ${done ? "bg-emerald-600" : "bg-slate-200"}`} />
                <div className={`text-[11px] font-medium leading-tight ${done ? "text-slate-900" : "text-slate-400"}`}>
                  {dynamicLabel}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Timestamped Timeline */}
      {timeline.length > 0 && (
        <div className="rounded-xl border border-slate-100 bg-slate-50/70 p-3.5 space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
            <Clock className="h-3.5 w-3.5 text-blue-600" /> Status Timeline
          </div>
          <div className="space-y-2">
            {timeline.map((ev, idx) => (
              <div key={`${ev.stage}-${idx}`} className="flex items-start justify-between gap-3 text-xs">
                <div className="flex items-start gap-2">
                  {ev.stage === "cancelled" ? (
                    <XCircle className="h-3.5 w-3.5 text-red-500 mt-0.5 shrink-0" />
                  ) : ev.stage === "out_for_delivery" ? (
                    <Truck className="h-3.5 w-3.5 text-blue-600 mt-0.5 shrink-0" />
                  ) : ev.stage === "ready_for_pickup" ? (
                    <Package className="h-3.5 w-3.5 text-emerald-600 mt-0.5 shrink-0" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600 mt-0.5 shrink-0" />
                  )}
                  <div>
                    <span className="font-semibold text-slate-800">{ev.label}</span>
                    {ev.note && <span className="ml-1.5 text-slate-500">— {ev.note}</span>}
                  </div>
                </div>
                <span className="text-[11px] text-slate-400 whitespace-nowrap tabular-nums">
                  {new Date(ev.timestamp).toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Payment & Transaction Status */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <CreditCard className="h-4 w-4 text-blue-600 shrink-0" />
            <span className="font-semibold text-slate-800">Payment Status:</span>
            <span
              data-testid="payment-status-badge"
              className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-bold tracking-wide ${paymentBadgeClass}`}
            >
              {paymentStatusLabel}
            </span>
            {order.status === "partial_paid" && Number(order.balance_due || 0) > 0 && (
              <span className="text-[11px] font-medium text-emerald-700">
                (Advance Paid ₹{Number(order.paid_amount || 0).toLocaleString()} · Balance ₹{Number(order.balance_due || 0).toLocaleString()} at{" "}
                {order.fulfilment_type === "pickup" ? "pickup" : "delivery"})
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {canCashfreePay && (
              <>
                <button
                  type="button"
                  onClick={handleCashfreePayNow}
                  disabled={cfPaying || cfVerifying}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  <CreditCard className="h-3.5 w-3.5" />
                  {cfPaying ? "Opening Cashfree..." : cfVerifying ? "Verifying..." : "Pay Now"}
                </button>
                <button
                  type="button"
                  onClick={handleVerifyStatusOnly}
                  disabled={cfPaying || cfVerifying}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${cfVerifying ? "animate-spin" : ""}`} />
                  {cfVerifying ? "Checking..." : "Verify Status"}
                </button>
              </>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600">
          <span>
            Mode:{" "}
            <strong className="text-slate-800">
              {isCashOnPickup ? "Cash on Pickup" : isDemoMode ? "Demo Gateway (Simulated)" : order.payment_mode === "partial" ? "Advance Online + Balance" : "Online (Cashfree Sandbox)"}
            </strong>
          </span>
          <span>
            Payable Now: <strong className="text-slate-800">₹{Number(order.payable_now_amount ?? order.total_amount).toLocaleString()}</strong>
          </span>
          <span>
            Paid: <strong className="text-slate-800">₹{Number(order.paid_amount || 0).toLocaleString()}</strong>
          </span>
          {cfSessionInfo?.cf_order_id && (
            <span className="font-mono text-[10px] text-slate-500">CF Ref: {cfSessionInfo.cf_order_id}</span>
          )}
        </div>

        {cfFeedback && (
          <div
            data-testid="cashfree-feedback"
            className={`rounded-lg border px-3 py-2 text-xs flex items-start gap-2 ${
              cfFeedback.status === "SUCCESS"
                ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                : cfFeedback.status === "FAILED"
                  ? "border-red-200 bg-red-50 text-red-800"
                  : "border-amber-200 bg-amber-50 text-amber-900"
            }`}
          >
            {cfFeedback.status === "SUCCESS" ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
            ) : cfFeedback.status === "FAILED" ? (
              <XCircle className="h-4 w-4 text-red-600 shrink-0 mt-0.5" />
            ) : (
              <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
            )}
            <span>{cfFeedback.message}</span>
          </div>
        )}
      </div>

      {cancelMsg && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          {cancelMsg}
        </div>
      )}

      {/* Direct Contact, Navigation & Cancellation */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-100 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {telUrl && (
            <a
              href={telUrl}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Phone className="h-3.5 w-3.5 text-blue-600" /> Call Shop
            </a>
          )}
          {waLink && (
            <a
              href={waLink}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-700"
            >
              <MessageCircle className="h-3.5 w-3.5" /> WhatsApp Shop
            </a>
          )}
          {(supplier?.navigation_url || order.navigation_url) && (
            <a
              href={supplier?.navigation_url || order.navigation_url || "#"}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 font-semibold text-blue-700 hover:bg-blue-100"
            >
              <Navigation className="h-3.5 w-3.5" /> Directions
            </a>
          )}
          {(supplier?.maps_url || order.maps_url) && (
            <a
              href={supplier?.maps_url || order.maps_url || "#"}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-slate-600 hover:bg-slate-50"
            >
              <MapPin className="h-3.5 w-3.5" /> Map <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canDemoPay && onPayDemo && (
            <button
              type="button"
              onClick={() => onPayDemo(order)}
              className="rounded-lg bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-700"
            >
              Complete Demo Payment
            </button>
          )}
          {canCancel && (
            <button
              type="button"
              onClick={handleCancel}
              disabled={cancelling}
              className="rounded-lg border border-red-200 px-3 py-1.5 font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50"
            >
              {cancelling ? "Cancelling..." : "Cancel Order"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
