import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  MessageCircle,
  Package,
  Phone,
  RefreshCw,
  Send,
  Store,
} from "lucide-react";
import { apiFetch } from "../api";
import { LIVE_POLL_INTERVAL_MS, useLiveFeedPolling } from "../hooks/useLiveFeedPolling";
import { DealerAlert, OrderRecord } from "../types";
import { OrderTrackingCard, buildWhatsappLink } from "./PickupQrCode";

interface Props {
  paymentMode?: "demo" | "cashfree_sandbox";
  customerPhone?: string;
  initialOrderId?: string | null;
  onOrderOrNotificationChange?: () => void;
  onPayDemo?: (order: OrderRecord) => void;
}

export const OrdersPanel: React.FC<Props> = ({
  paymentMode = "cashfree_sandbox",
  customerPhone,
  initialOrderId,
  onOrderOrNotificationChange,
  onPayDemo,
}) => {
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [inquiries, setInquiries] = useState<DealerAlert[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(initialOrderId || null);
  const [trackingDetail, setTrackingDetail] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [trackingError, setTrackingError] = useState<string | null>(null);
  const [activeSubTab, setActiveSubTab] = useState<"orders" | "inquiries">("orders");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ordRes, inqRes] = await Promise.all([
        apiFetch<{ orders: OrderRecord[] }>("/api/v1/orders"),
        apiFetch<{ inquiries: DealerAlert[] }>("/api/v1/inquiries/availability/mine").catch(() => ({ inquiries: [] })),
      ]);
      const list = ordRes.orders || [];
      setOrders(list);
      setInquiries(inqRes.inquiries || []);
      if (initialOrderId && list.some((o) => o.id === initialOrderId)) {
        setSelectedOrderId(initialOrderId);
      } else if (list.length > 0 && (!selectedOrderId || !list.some((o) => o.id === selectedOrderId))) {
        setSelectedOrderId(list[0].id);
      }
    } catch (err: any) {
      setError(err?.message || "Failed to load your order history. Please try again.");
    } finally {
      setLoading(false);
    }
  }, [initialOrderId, selectedOrderId]);

  const loadTracking = useCallback(async (oid: string | null) => {
    if (!oid) {
      setTrackingDetail(null);
      return;
    }
    setTrackingError(null);
    try {
      const tr = await apiFetch<any>(`/api/v1/orders/${oid}/tracking`);
      setTrackingDetail(tr);
    } catch (err: any) {
      setTrackingError(err?.message || "Unable to load live order tracking.");
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    if (initialOrderId) {
      setSelectedOrderId(initialOrderId);
      setActiveSubTab("orders");
    }
  }, [initialOrderId]);

  useEffect(() => {
    loadTracking(selectedOrderId);
  }, [selectedOrderId, loadTracking]);

  // Isolated 5-minute background polling for order status & quote inquiry updates only
  const pollOrdersLiveFeed = useCallback(async () => {
    try {
      const [ordRes, inqRes] = await Promise.all([
        apiFetch<{ orders: OrderRecord[] }>("/api/v1/orders"),
        apiFetch<{ inquiries: DealerAlert[] }>("/api/v1/inquiries/availability/mine").catch(() => ({ inquiries: [] })),
      ]);
      setOrders(ordRes.orders || []);
      setInquiries(inqRes.inquiries || []);
      if (selectedOrderId) {
        const tr = await apiFetch<any>(`/api/v1/orders/${selectedOrderId}/tracking`).catch(() => null);
        if (tr) setTrackingDetail(tr);
      }
    } catch {
      // keep existing order/inquiry state on transient poll error
    }
  }, [selectedOrderId]);

  useLiveFeedPolling(pollOrdersLiveFeed, true, LIVE_POLL_INTERVAL_MS);

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Package className="h-5 w-5 text-emerald-600" />
            <div>
              <h2 className="font-bold text-slate-900">Order History, Tracking &amp; Inquiries</h2>
              <p className="text-xs text-slate-500">
                Track confirmed orders separately from your Ask Availability quote requests.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <div className="inline-flex rounded-xl bg-slate-100 p-1">
              <button
                type="button"
                onClick={() => setActiveSubTab("orders")}
                className={`rounded-lg px-3 py-1.5 font-semibold transition ${
                  activeSubTab === "orders" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Orders ({orders.length})
              </button>
              <button
                type="button"
                onClick={() => setActiveSubTab("inquiries")}
                className={`rounded-lg px-3 py-1.5 font-semibold transition ${
                  activeSubTab === "inquiries" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Availability Inquiries ({inquiries.length})
              </button>
            </div>
            <button
              type="button"
              onClick={() => {
                loadAll();
                if (selectedOrderId) loadTracking(selectedOrderId);
              }}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
            </button>
          </div>
        </div>

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-red-600 shrink-0" />
              <span>{error}</span>
            </div>
            <button
              type="button"
              onClick={loadAll}
              className="rounded-lg bg-red-600 px-3 py-1 font-semibold text-white hover:bg-red-700 shrink-0"
            >
              Retry
            </button>
          </div>
        )}

        {activeSubTab === "orders" ? (
          loading && orders.length === 0 ? (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              <div className="lg:col-span-5 space-y-2">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="rounded-xl border border-slate-200 p-4 animate-pulse space-y-2">
                    <div className="h-4 w-40 rounded bg-slate-200" />
                    <div className="h-3 w-52 rounded bg-slate-100" />
                  </div>
                ))}
              </div>
              <div className="lg:col-span-7 rounded-xl border border-slate-200 p-8 animate-pulse h-48 bg-slate-50" />
            </div>
          ) : orders.length === 0 && !error ? (
            <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-8 text-center space-y-2">
              <Package className="h-8 w-8 text-slate-300 mx-auto" />
              <div className="text-sm font-semibold text-slate-800">No orders placed yet</div>
              <p className="text-xs text-slate-500">
                Select any listed product in Find and click Buy Now or add items to your Cart to place an order.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              <div className="lg:col-span-5 space-y-2.5 max-h-[34rem] overflow-y-auto pr-1">
                {orders.map((o) => {
                  const pStatus = (o.payment_status || "pending").toUpperCase().replace(/_/g, " ");
                  const stageLabel = (o.tracking_stage || o.status || "order_placed").replace(/_/g, " ");
                  const img = o.product_image || o.items?.[0]?.image_url;
                  return (
                    <button
                      key={o.id}
                      type="button"
                      onClick={() => setSelectedOrderId(o.id)}
                      className={`w-full text-left rounded-xl border p-3.5 text-xs transition flex gap-3 ${
                        selectedOrderId === o.id
                          ? "border-blue-500 bg-blue-50/40 ring-1 ring-blue-200"
                          : "border-slate-200 bg-white hover:border-slate-300"
                      }`}
                    >
                      {img ? (
                        <img
                          src={img}
                          alt={o.part_name || "Part"}
                          className="h-12 w-12 rounded-lg object-cover border border-slate-200 shrink-0 bg-slate-100"
                        />
                      ) : (
                        <div className="h-12 w-12 rounded-lg border border-slate-200 bg-slate-50 flex items-center justify-center shrink-0 text-slate-400">
                          <Package className="h-5 w-5" />
                        </div>
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-center justify-between gap-2 font-semibold text-slate-900">
                          <span className="truncate">
                            {o.order_code || `#${o.id.slice(0, 8)}`} · {o.part_name || "Spare Part"}
                          </span>
                          <span className="shrink-0 rounded-full bg-white border px-2 py-0.5 text-[10px] capitalize">
                            {stageLabel}
                          </span>
                        </div>
                        <div className="text-slate-600 truncate">
                          {o.supplier_name || "Shop"} · Qty {o.quantity} ·{" "}
                          <strong className="text-slate-900">₹{Number(o.total_amount).toLocaleString()}</strong>
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-slate-400">
                          <span>{new Date(o.created_at).toLocaleString()}</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              pStatus === "PAID"
                                ? "bg-emerald-50 text-emerald-700"
                                : pStatus === "FAILED" || pStatus === "CANCELLED"
                                  ? "bg-red-50 text-red-700"
                                  : "bg-amber-50 text-amber-800"
                            }`}
                          >
                            {pStatus}
                          </span>
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>

              <div className="lg:col-span-7">
                {trackingError && (
                  <div className="mb-3 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-800 flex items-center justify-between">
                    <span>{trackingError}</span>
                    <button
                      type="button"
                      onClick={() => loadTracking(selectedOrderId)}
                      className="rounded-lg bg-red-600 px-2.5 py-1 font-semibold text-white"
                    >
                      Retry
                    </button>
                  </div>
                )}
                {trackingDetail?.order ? (
                  <OrderTrackingCard
                    order={trackingDetail.order}
                    paymentMode={paymentMode}
                    customerPhone={customerPhone}
                    supplier={trackingDetail.supplier}
                    onPayDemo={onPayDemo}
                    onRefresh={() => {
                      loadAll();
                      loadTracking(selectedOrderId);
                    }}
                    onUpdated={async (upd) => {
                      setTrackingDetail((prev: any) => (prev ? { ...prev, order: upd } : prev));
                      await loadAll();
                      if (selectedOrderId) await loadTracking(selectedOrderId);
                      onOrderOrNotificationChange?.();
                    }}
                  />
                ) : (
                  <div className="rounded-xl border border-dashed border-slate-200 p-8 text-center text-xs text-slate-500">
                    Select an order to view its live tracking timeline, payment status, and pickup QR code.
                  </div>
                )}
              </div>
            </div>
          )
        ) : inquiries.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-8 text-center space-y-2">
            <Send className="h-8 w-8 text-slate-300 mx-auto" />
            <div className="text-sm font-semibold text-slate-800">No availability inquiries yet</div>
            <p className="text-xs text-slate-500">
              Use Ask Availability on any dealer card when a spare part is unlisted or out of stock.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {inquiries.map((inq) => {
              const q = inq.quote || inq.quotation;
              const respStatus =
                inq.response_status ||
                (inq.status === "closed" || q?.availability === "out_of_stock"
                  ? "not_available"
                  : q?.availability === "partial"
                    ? "partial"
                    : inq.status === "quoted" || q
                      ? "available"
                      : "pending");
              const statusBadge =
                respStatus === "available"
                  ? { label: "Available", cls: "bg-emerald-100 text-emerald-800" }
                  : respStatus === "partial"
                    ? { label: "Partial", cls: "bg-amber-100 text-amber-800" }
                    : respStatus === "not_available"
                      ? { label: "Not Available", cls: "bg-red-100 text-red-700" }
                      : { label: "Pending", cls: "bg-slate-100 text-slate-700" };
              const items = inq.items && inq.items.length > 0 ? inq.items : null;
              const waUrl = inq.whatsapp_link || buildWhatsappLink(inq.supplier_phone, inq.message_body);
              return (
                <div key={inq.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-sm text-slate-900">{inq.part_name}</span>
                        {inq.is_multi_item && items && (
                          <span className="rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-bold text-blue-800">
                            {items.length} Items
                          </span>
                        )}
                        {inq.quantity != null && (
                          <span className="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700">
                            Total Qty: {inq.quantity}
                          </span>
                        )}
                        <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${statusBadge.cls}`}>
                          {statusBadge.label}
                        </span>
                      </div>
                      <div className="text-slate-600 flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center gap-1 font-medium">
                          <Store className="h-3.5 w-3.5 text-blue-600" /> {inq.supplier_name || "Dealer"}
                        </span>
                        <span>· {new Date(inq.created_at).toLocaleString()}</span>
                      </div>
                      {inq.product_details && !inq.is_multi_item && (
                        <div className="text-slate-600">Details: {inq.product_details}</div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {inq.supplier_phone && (
                        <a
                          href={`tel:${inq.supplier_phone.replace(/\s+/g, "")}`}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                        >
                          <Phone className="h-3 w-3 text-blue-600" /> Call Dealer
                        </a>
                      )}
                      {waUrl && (
                        <a
                          href={waUrl}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 font-semibold text-white hover:bg-emerald-700"
                        >
                          <MessageCircle className="h-3 w-3" /> Open WhatsApp Web
                        </a>
                      )}
                    </div>
                  </div>

                  {items && (inq.is_multi_item || items.length > 1) && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-2.5 space-y-1.5">
                      <div className="text-[11px] font-semibold text-slate-600 uppercase tracking-wide">
                        Requested Parts ({items.length})
                      </div>
                      {items.map((it) => {
                        const itSt =
                          it.status === "available"
                            ? { label: "Available", cls: "bg-emerald-100 text-emerald-800" }
                            : it.status === "partial"
                              ? { label: "Partial", cls: "bg-amber-100 text-amber-800" }
                              : it.status === "not_available"
                                ? { label: "Not Available", cls: "bg-red-100 text-red-700" }
                                : { label: "Pending", cls: "bg-slate-200 text-slate-700" };
                        return (
                          <div
                            key={it.item_id}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                          >
                            <div className="min-w-0">
                              <span className="font-semibold text-slate-900">
                                {it.quantity}x {it.part_name}
                              </span>
                              {it.model_number && <span className="text-slate-500"> ({it.model_number})</span>}
                              {it.product_details && <span className="text-slate-500"> · {it.product_details}</span>}
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                              {it.quote?.unit_price != null && (
                                <span className="font-bold text-slate-900 tabular-nums">
                                  ₹{Number(it.quote.unit_price).toLocaleString()}/unit
                                </span>
                              )}
                              {it.quote?.condition && (
                                <span className="text-slate-600 capitalize">{it.quote.condition}</span>
                              )}
                              {it.quote?.brand && <span className="text-slate-600">{it.quote.brand}</span>}
                              {(it.quote?.delivery_text || it.quote?.delivery_days != null) && (
                                <span className="text-slate-600">
                                  {it.quote.delivery_text ||
                                    (it.quote.delivery_days === 0 ? "Same day" : `${it.quote.delivery_days}d ETA`)}
                                </span>
                              )}
                              <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${itSt.cls}`}>
                                {itSt.label}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {respStatus === "not_available" && !q?.unit_price ? (
                    <div className="rounded-xl border border-red-200 bg-red-50/70 p-3 text-red-900">
                      <span className="font-bold">Not Available:</span> {inq.supplier_name || "This shop"} marked this request as unavailable and closed it.
                      {q?.notes ? ` (${q.notes})` : ""}
                    </div>
                  ) : (
                    q && (
                      <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 p-3 space-y-1">
                        <div className="flex items-center gap-1.5 font-bold text-emerald-900">
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> Dealer Quote Received
                        </div>
                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-700">
                          <span>
                            Status: <strong className="capitalize">{statusBadge.label}</strong>
                          </span>
                          {q.unit_price != null && (
                            <span>
                              Quoted Price: <strong>₹{Number(q.unit_price).toLocaleString()}/unit</strong>
                            </span>
                          )}
                          {q.condition && (
                            <span>
                              Condition: <strong className="capitalize">{q.condition}</strong>
                            </span>
                          )}
                          {q.brand && (
                            <span>
                              Brand: <strong>{q.brand}</strong>
                            </span>
                          )}
                          {q.stock_quantity != null && <span>Stock: {q.stock_quantity} pcs</span>}
                          {q.shipping_cost != null && <span>Delivery Fee: ₹{q.shipping_cost}</span>}
                          {(q.delivery_text || q.delivery_days != null) && (
                            <span>
                              ETA: {q.delivery_text || (q.delivery_days === 0 ? "Same day" : `${q.delivery_days} day(s)`)}
                            </span>
                          )}
                          {(q.warranty_text || q.warranty_months != null) && (
                            <span>
                              Warranty: {q.warranty_text || `${q.warranty_months} month(s)`}
                            </span>
                          )}
                        </div>
                        {q.notes && <div className="text-slate-600 italic">&ldquo;{q.notes}&rdquo;</div>}
                      </div>
                    )
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
