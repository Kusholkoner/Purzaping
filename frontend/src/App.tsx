import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Bell,
  Check,
  CreditCard,
  Database,
  Factory,
  LogOut,
  Minus,
  Package,
  Plus,
  Search,
  ShoppingBag,
  ShoppingCart,
  Store,
  Trash2,
  Truck,
  Navigation,
  User,
  Users,
  X,
} from "lucide-react";
import { apiFetch, hasStoredSession, setAuthSession } from "./api";
import { LIVE_POLL_INTERVAL_MS, useLiveFeedPolling } from "./hooks/useLiveFeedPolling";
import { AuthScreen } from "./components/AuthScreen";
import { DealerDashboard } from "./components/DealerDashboard";
import { OrdersPanel } from "./components/OrdersPanel";
import { ProfilePanel } from "./components/ProfilePanel";
import { SellingMarketplace } from "./components/SellingMarketplace";
import { UserWorkspace } from "./components/UserWorkspace";
import { AppNotification, CartSummary, Location, OrderRecord } from "./types";

const USER_LOCATION_STORAGE_KEY = "pf_user_location";
const DEFAULT_FALLBACK_LOCATION: Location = { lat: 18.6298, lng: 73.7997 };

type StoredLocationState = {
  location: Location;
  source: "gps" | "manual" | "profile";
};

function readStoredLocation(): StoredLocationState | null {
  try {
    const raw = localStorage.getItem(USER_LOCATION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed.lat === "number" &&
      typeof parsed.lng === "number" &&
      Number.isFinite(parsed.lat) &&
      Number.isFinite(parsed.lng)
    ) {
      const source = parsed.source === "gps" || parsed.source === "profile" ? parsed.source : "manual";
      return { location: { lat: parsed.lat, lng: parsed.lng }, source };
    }
  } catch {
    // ignore invalid storage
  }
  return null;
}

export function App() {
  const initialStoredLoc = React.useMemo(() => readStoredLocation(), []);
  const [buyerView, setBuyerView] = useState<"find" | "sell" | "orders" | "profile">("find");
  const [dealerView, setDealerView] = useState<"customers" | "stock" | "sell" | "profile">("customers");
  const [authRequired, setAuthRequired] = useState(false);
  const [checkingAuth, setCheckingAuth] = useState(true);

  const [userLocation, setUserLocation] = useState<Location>(
    initialStoredLoc?.location || DEFAULT_FALLBACK_LOCATION
  );
  const [gpsStatus, setGpsStatus] = useState<"detecting" | "granted" | "manual">(
    initialStoredLoc ? (initialStoredLoc.source === "gps" ? "granted" : "manual") : "detecting"
  );
  const hasExplicitLocationRef = React.useRef<boolean>(Boolean(initialStoredLoc));
  const [companyName, setCompanyName] = useState("My Company");
  const [contactPhone, setContactPhone] = useState("");
  const [userName, setUserName] = useState("Account");
  const [userRole, setUserRole] = useState<"buyer" | "supplier" | "admin">("buyer");
  const [paymentMode, setPaymentMode] = useState<"demo" | "cashfree_sandbox">("cashfree_sandbox");
  const [resumeSid, setResumeSid] = useState<string | null>(null);

  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifOpen, setNotifOpen] = useState(false);

  // Navigation sync for Order History & Dealer Dashboard notifications
  const [focusOrderId, setFocusOrderId] = useState<string | null>(null);
  const [dealerExternalNav, setDealerExternalNav] = useState<{
    supplierId?: string | null;
    subTab?: "directory" | "quotes" | "orders";
    nonce?: number;
  } | null>(null);

  // Persistent Shopping Cart state & Checkout Drawer
  const [cart, setCart] = useState<CartSummary | null>(null);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartBusy, setCartBusy] = useState(false);
  const [cartError, setCartError] = useState<string | null>(null);
  const [cartFulfilment, setCartFulfilment] = useState<"pickup" | "courier">("pickup");
  const [cartPayment, setCartPayment] = useState<"full" | "partial" | "cash_on_pickup">("full");
  const [cartPickupWindow, setCartPickupWindow] = useState("Mon–Sat, 9:30 AM – 7:00 PM");
  const [cartDeliveryAddress, setCartDeliveryAddress] = useState("Plot 5, MIDC Bhosari, Pune");
  const [cartCustomerName, setCartCustomerName] = useState("");
  const [cartCustomerPhone, setCartCustomerPhone] = useState("");

  // Demo pay modal shared with OrdersPanel
  const [demoPayOrder, setDemoPayOrder] = useState<OrderRecord | null>(null);
  const [demoPaying, setDemoPaying] = useState(false);
  const [ordersRefreshKey, setOrdersRefreshKey] = useState(0);

  const updateUserLocation = useCallback(
    (loc: Location, source: "gps" | "manual" | "profile" = "manual") => {
      const normalized = {
        lat: Number(loc.lat.toFixed(5)),
        lng: Number(loc.lng.toFixed(5)),
      };
      hasExplicitLocationRef.current = true;
      setUserLocation(normalized);
      setGpsStatus(source === "gps" ? "granted" : "manual");
      try {
        localStorage.setItem(USER_LOCATION_STORAGE_KEY, JSON.stringify({ ...normalized, source }));
      } catch {
        // ignore storage errors
      }
    },
    []
  );

  const detectGps = useCallback(() => {
    if (!navigator.geolocation) {
      setGpsStatus("manual");
      return;
    }
    setGpsStatus("detecting");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        updateUserLocation(
          {
            lat: pos.coords.latitude,
            lng: pos.coords.longitude,
          },
          "gps"
        );
      },
      () => {
        setGpsStatus("manual");
      },
      { enableHighAccuracy: false, timeout: 7000 }
    );
  }, [updateUserLocation]);

  const loadNotifications = useCallback(async () => {
    try {
      const res = await apiFetch<{ unread_count: number; notifications: AppNotification[] }>("/api/v1/notifications");
      setNotifications(res.notifications || []);
      setUnreadCount(res.unread_count || 0);
    } catch {
      // ignore
    }
  }, []);

  const loadCart = useCallback(async (): Promise<CartSummary | void> => {
    try {
      const res = await apiFetch<CartSummary & { status: string }>("/api/v1/cart");
      setCart(res);
      return res;
    } catch {
      // ignore
    }
  }, []);

  const loadSessionAndProfile = async () => {
    setCheckingAuth(true);
    try {
      const h = await apiFetch<any>("/health").catch(() => null);
      if (h?.payment_mode === "cashfree_sandbox" || h?.payment_mode === "demo") {
        setPaymentMode(h.payment_mode);
      }
      if (h && h.auth_mode !== "disabled" && !hasStoredSession()) {
        setAuthRequired(true);
        return;
      }
      const p = await apiFetch<any>("/api/v1/profile");
      setAuthRequired(false);
      if (p.user?.full_name) setUserName(p.user.full_name);
      if (p.user?.role) setUserRole(p.user.role);
      if (p.user?.phone) setContactPhone(p.user.phone);
      if (p.company?.name) setCompanyName(p.company.name);
      if (p.company?.address) setCartDeliveryAddress(p.company.address);
      if (p.locations?.length && !hasExplicitLocationRef.current && !readStoredLocation()) {
        updateUserLocation({ lat: p.locations[0].lat, lng: p.locations[0].lng }, "profile");
      }
      await Promise.all([loadNotifications(), loadCart()]);
    } catch (err: any) {
      if (err?.status === 401) {
        setAuthSession(null, null);
        setAuthRequired(true);
      }
    } finally {
      setCheckingAuth(false);
    }
  };

  useEffect(() => {
    if (!hasExplicitLocationRef.current) {
      detectGps();
    }
    loadSessionAndProfile();
  }, []);

  useLiveFeedPolling(loadNotifications, !authRequired, LIVE_POLL_INTERVAL_MS);

  const signOut = () => {
    setAuthSession(null, null);
    try {
      localStorage.removeItem(USER_LOCATION_STORAGE_KEY);
    } catch {
      // ignore
    }
    hasExplicitLocationRef.current = false;
    setUserName("Account");
    setCart(null);
    setNotifications([]);
    setUnreadCount(0);
    setAuthRequired(true);
  };

  const markNotifRead = async (id: string) => {
    await apiFetch(`/api/v1/notifications/${id}/read`, { method: "POST" });
    await loadNotifications();
  };

  const markAllRead = async () => {
    await apiFetch("/api/v1/notifications/read-all", { method: "POST" });
    await loadNotifications();
  };

  const isDealer = userRole === "supplier";

  const handleNotificationClick = async (n: AppNotification) => {
    if (!n.read) {
      await markNotifRead(n.id).catch(() => null);
    }
    setNotifOpen(false);
    if (isDealer) {
      if (n.link_tab === "orders" || n.kind === "dealer_order") {
        setDealerView("customers");
        setDealerExternalNav({
          supplierId: n.supplier_id || null,
          subTab: "orders",
          nonce: Date.now(),
        });
      } else if (n.link_tab === "quotes" || n.kind === "dealer_alert") {
        setDealerView("customers");
        setDealerExternalNav({
          supplierId: n.supplier_id || null,
          subTab: "quotes",
          nonce: Date.now(),
        });
      } else if (n.link_tab === "surplus" || n.kind?.startsWith("surplus")) {
        setDealerView("sell");
      } else {
        setDealerView("customers");
      }
      return;
    }

    if (n.kind === "order_status" || n.link_tab === "orders") {
      setFocusOrderId(n.ref_id || null);
      setBuyerView("orders");
    } else if (n.kind === "quote_received" || n.link_tab === "inquiries") {
      setFocusOrderId(null);
      setBuyerView("orders");
    } else if (n.kind?.startsWith("surplus")) {
      setBuyerView("sell");
    }
  };

  const updateCartItemQty = async (cartItemId: string, nextQty: number) => {
    setCartBusy(true);
    setCartError(null);
    try {
      const updated = await apiFetch<CartSummary>(`/api/v1/cart/items/${cartItemId}`, {
        method: "PATCH",
        body: JSON.stringify({ quantity: Math.max(0, nextQty) }),
      });
      setCart(updated);
    } catch (err: any) {
      setCartError(err?.message || "Could not update quantity.");
    } finally {
      setCartBusy(false);
    }
  };

  const removeCartItem = async (cartItemId: string) => {
    setCartBusy(true);
    setCartError(null);
    try {
      const updated = await apiFetch<CartSummary>(`/api/v1/cart/items/${cartItemId}`, {
        method: "DELETE",
      });
      setCart(updated);
    } catch (err: any) {
      setCartError(err?.message || "Could not remove cart item.");
    } finally {
      setCartBusy(false);
    }
  };

  const clearWholeCart = async () => {
    setCartBusy(true);
    setCartError(null);
    try {
      const updated = await apiFetch<CartSummary>("/api/v1/cart", { method: "DELETE" });
      setCart(updated);
    } catch (err: any) {
      setCartError(err?.message || "Could not clear cart.");
    } finally {
      setCartBusy(false);
    }
  };

  const submitCartCheckout = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cart || cart.items.length === 0 || cartBusy) return;
    setCartBusy(true);
    setCartError(null);
    try {
      const rand =
        typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID().slice(0, 8) : `${Date.now()}`;
      const res = await apiFetch<{
        status: string;
        orders: OrderRecord[];
        order: OrderRecord;
        checkout_id?: string | null;
        total_payable_now: number;
      }>("/api/v1/orders/purchase", {
        method: "POST",
        body: JSON.stringify({
          source: "cart",
          items: cart.items.map((it) => ({ inventory_id: it.inventory_id, quantity: it.quantity })),
          fulfilment_type: cartFulfilment,
          payment_option: cartPayment,
          pickup_window: cartFulfilment === "pickup" ? cartPickupWindow : undefined,
          delivery_address: cartFulfilment === "courier" ? cartDeliveryAddress : undefined,
          customer_name: (cartCustomerName || companyName || "").trim() || undefined,
          customer_phone: (cartCustomerPhone || contactPhone || "").trim() || undefined,
          idempotency_key: `cart-${Date.now()}-${rand}`,
        }),
      });
      await loadCart();
      await loadNotifications();
      setCartOpen(false);
      setFocusOrderId(res.order?.id || null);
      setOrdersRefreshKey((k) => k + 1);
      setBuyerView("orders");
      if (paymentMode === "demo" && cartPayment !== "cash_on_pickup" && res.order) {
        setDemoPayOrder(res.order);
      }
    } catch (err: any) {
      setCartError(err?.message || "Cart checkout failed. Please verify stock and try again.");
      await loadCart();
    } finally {
      setCartBusy(false);
    }
  };

  if (checkingAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#0B1120] text-white">
        <div className="flex flex-col items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-white text-[#0B1120] flex items-center justify-center font-bold">
            PZ
          </div>
          <span className="text-xs uppercase tracking-[0.2em] text-slate-400">Loading Purzaping</span>
        </div>
      </div>
    );
  }

  if (authRequired) {
    return <AuthScreen fullScreen onAuthenticated={loadSessionAndProfile} />;
  }

  const navItems = isDealer
    ? [
        { id: "customers", label: "Customer Management", icon: Users },
        { id: "stock", label: "Stock Management", icon: Database },
        { id: "sell", label: "Surplus", icon: Factory },
        { id: "profile", label: "Profile Management", icon: Store },
      ]
    : [
        { id: "find", label: "Find", icon: Search },
        { id: "sell", label: "Surplus", icon: Factory },
        { id: "orders", label: "Orders", icon: ShoppingBag },
        { id: "profile", label: "Profile", icon: User },
      ];

  const activeTab = isDealer ? dealerView : buyerView;

  return (
    <div className="min-h-screen bg-[#F5F6F8] text-[#111827]">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-slate-900 font-bold text-xs text-white tracking-tighter">
              PZ
            </div>
            <div>
              <div className="text-sm font-bold tracking-[0.12em] uppercase text-slate-900">Purzaping</div>
              <div className="text-[10px] font-medium text-slate-500">
                {isDealer ? "Dealership Portal" : "Company Buyer Portal"}
              </div>
            </div>
          </div>

          <nav className="flex items-center gap-1 rounded-full bg-slate-100 p-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  onClick={() => (isDealer ? setDealerView(item.id as any) : setBuyerView(item.id as any))}
                  className={`inline-flex items-center gap-1.5 rounded-full px-4 py-1.5 text-xs font-semibold transition ${
                    activeTab === item.id ? "bg-slate-900 text-white shadow-xs" : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" /> {item.label}
                </button>
              );
            })}
          </nav>

          <div className="flex items-center gap-2 relative">
            {!isDealer && (
              <button
                type="button"
                onClick={() => {
                  setCartCustomerName((prev) => prev || companyName);
                  setCartCustomerPhone((prev) => prev || contactPhone);
                  setCartError(null);
                  setCartOpen(true);
                  loadCart();
                }}
                className="relative inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition"
                title="Shopping Cart"
              >
                <ShoppingCart className="h-4 w-4 text-slate-700" />
                <span className="hidden sm:inline">Cart</span>
                {cart && cart.total_units > 0 && (
                  <span className="flex h-4 min-w-4 items-center justify-center rounded-full bg-slate-900 px-1 text-[10px] font-bold text-white tabular-nums">
                    {cart.total_units}
                  </span>
                )}
              </button>
            )}

            <button
              type="button"
              onClick={() => setNotifOpen(!notifOpen)}
              className="relative rounded-full border border-slate-200 bg-white p-2 text-slate-600 hover:bg-slate-50 transition"
              title="Notifications"
            >
              <Bell className="h-4 w-4" />
              {unreadCount > 0 && (
                <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-blue-600 px-1 text-[10px] font-bold text-white">
                  {unreadCount}
                </span>
              )}
            </button>

            {notifOpen && (
              <div className="absolute right-0 top-12 z-50 w-80 sm:w-96 rounded-2xl border border-slate-200 bg-white p-3 shadow-xl space-y-2">
                <div className="flex items-center justify-between border-b pb-2 text-xs">
                  <span className="font-bold text-slate-900">Notifications</span>
                  {unreadCount > 0 && (
                    <button onClick={markAllRead} className="font-semibold text-blue-600 hover:underline">
                      Mark all read
                    </button>
                  )}
                </div>
                <div className="max-h-80 overflow-y-auto space-y-1.5">
                  {notifications.length === 0 ? (
                    <div className="py-4 text-center text-xs text-slate-500">No notifications yet.</div>
                  ) : (
                    notifications.map((n) => (
                      <button
                        key={n.id}
                        onClick={() => handleNotificationClick(n)}
                        className={`w-full text-left rounded-xl p-2.5 text-xs border transition ${
                          n.read
                            ? "border-slate-100 bg-white text-slate-600 hover:bg-slate-50"
                            : "border-blue-200 bg-blue-50/70 text-slate-900 hover:bg-blue-50"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-semibold">{n.title}</span>
                          {!n.read && <span className="mt-1 h-2 w-2 rounded-full bg-blue-600 shrink-0" />}
                        </div>
                        <div className="text-[11px] opacity-85 mt-0.5">{n.body}</div>
                        <div className="text-[10px] text-slate-400 mt-1">
                          {new Date(n.created_at).toLocaleString()}
                        </div>
                      </button>
                    ))
                  )}
                </div>
              </div>
            )}

            <div className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3.5 py-1.5 text-xs font-semibold text-slate-900">
              {userName}
              <span className="text-[10px] uppercase tracking-wider text-slate-500">
                ({isDealer ? "Dealership" : "Company"})
              </span>
            </div>

            <button
              onClick={signOut}
              title="Sign out"
              className="rounded-full p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 transition"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 sm:px-5 py-5 space-y-5">
        {isDealer ? (
          dealerView === "sell" ? (
            <SellingMarketplace
              userLocation={userLocation}
              companyName={companyName}
              contactPhone={contactPhone}
            />
          ) : (
            <DealerDashboard
              userLocation={userLocation}
              activeSection={dealerView}
              onNavigateSection={(sec) => setDealerView(sec)}
              externalNav={dealerExternalNav}
              onNotificationsChanged={loadNotifications}
            />
          )
        ) : (
          <>
            <div className={buyerView === "find" ? "" : "hidden"}>
              <UserWorkspace
                userLocation={userLocation}
                gpsStatus={gpsStatus}
                onRequestGps={detectGps}
                onLocationChange={(loc) => updateUserLocation(loc, "manual")}
                companyName={companyName}
                contactPhone={contactPhone}
                paymentMode={paymentMode}
                resumeSessionId={resumeSid}
                onClearResume={() => setResumeSid(null)}
                onOrderOrNotificationChange={loadNotifications}
                cart={cart}
                onRefreshCart={loadCart}
                onOpenCart={() => {
                  setCartCustomerName((prev) => prev || companyName);
                  setCartCustomerPhone((prev) => prev || contactPhone);
                  setCartError(null);
                  setCartOpen(true);
                  loadCart();
                }}
                onNavigateToOrders={(ordId) => {
                  setFocusOrderId(ordId || null);
                  setBuyerView("orders");
                }}
              />
            </div>
            {buyerView === "sell" && (
              <SellingMarketplace
                userLocation={userLocation}
                companyName={companyName}
                contactPhone={contactPhone}
              />
            )}
            {buyerView === "orders" && (
              <OrdersPanel
                key={ordersRefreshKey}
                paymentMode={paymentMode}
                customerPhone={contactPhone}
                initialOrderId={focusOrderId}
                onOrderOrNotificationChange={loadNotifications}
                onPayDemo={(ord) => setDemoPayOrder(ord)}
              />
            )}
            {buyerView === "profile" && (
              <ProfilePanel
                paymentMode={paymentMode}
                onResumeSession={(sid) => {
                  setResumeSid(sid);
                  setBuyerView("find");
                }}
                onLocationUpdate={(loc) => updateUserLocation(loc, "manual")}
                onProfileSaved={(c, p) => {
                  if (c) setCompanyName(c);
                  if (p) setContactPhone(p);
                }}
                onOrderOrNotificationChange={loadNotifications}
              />
            )}
          </>
        )}
      </main>

      {/* Persistent Multi-Dealer Shopping Cart Drawer */}
      {cartOpen && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/60">
          <div className="w-full max-w-lg bg-white h-full shadow-2xl flex flex-col">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 bg-slate-50">
              <div>
                <h3 className="font-bold text-slate-900 text-base flex items-center gap-2">
                  <ShoppingCart className="h-4 w-4 text-blue-600" /> Shopping Cart
                </h3>
                <p className="text-xs text-slate-500">
                  {cart && cart.item_count > 0
                    ? `${cart.total_units} item(s) across ${cart.dealer_count} dealer(s)`
                    : "Your persisted cart"}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {cart && cart.items.length > 0 && (
                  <button
                    type="button"
                    disabled={cartBusy}
                    onClick={clearWholeCart}
                    className="text-xs font-semibold text-red-600 hover:underline px-2"
                  >
                    Clear
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setCartOpen(false)}
                  className="rounded-lg p-1 text-slate-500 hover:bg-slate-200/70"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              {cartError && (
                <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs font-medium text-red-700">
                  {cartError}
                </div>
              )}

              {cart?.has_stock_issues && cart.stock_issues.length > 0 && (
                <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900 space-y-1">
                  <div className="font-bold flex items-center gap-1.5">
                    <AlertTriangle className="h-4 w-4 text-amber-600" /> Stock Notice
                  </div>
                  {cart.stock_issues.map((iss, idx) => (
                    <div key={idx}>
                      {iss.part_name || "Item"}: {iss.reason}
                    </div>
                  ))}
                </div>
              )}

              {!cart || cart.items.length === 0 ? (
                <div className="py-16 text-center space-y-3">
                  <ShoppingCart className="h-10 w-10 text-slate-300 mx-auto" />
                  <div className="text-sm font-semibold text-slate-800">Your shopping cart is empty</div>
                  <p className="text-xs text-slate-500 max-w-xs mx-auto">
                    Browse spare parts under any dealer card and add items from one or multiple dealerships.
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      setCartOpen(false);
                      setBuyerView("find");
                    }}
                    className="rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    Browse Spare Parts
                  </button>
                </div>
              ) : (
                <>
                  {cart.dealer_groups.map((grp) => (
                    <div key={grp.supplier_id} className="rounded-2xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5">
                      <div className="flex items-center justify-between gap-2 text-xs border-b border-slate-200 pb-2">
                        <div>
                          <div className="font-bold text-slate-900">{grp.supplier_name}</div>
                          {grp.supplier_address && (
                            <div className="text-[11px] text-slate-500 truncate max-w-[260px]">
                              {grp.supplier_address}
                            </div>
                          )}
                        </div>
                        <div className="font-bold text-slate-900 tabular-nums">
                          ₹{Number(grp.subtotal).toLocaleString()}
                        </div>
                      </div>

                      <div className="space-y-2">
                        {grp.items.map((item) => {
                          const maxStock = item.available_stock ?? 999;
                          return (
                            <div
                              key={item.id}
                              className="flex items-start justify-between gap-3 rounded-xl border border-slate-200 bg-white p-2.5 text-xs"
                            >
                              <div className="flex items-start gap-2.5 min-w-0 flex-1">
                                {item.image_url ? (
                                  <img
                                    src={item.image_url}
                                    alt={item.part_name}
                                    onError={(e) => {
                                      (e.currentTarget as HTMLImageElement).style.display = "none";
                                    }}
                                    className="h-10 w-10 rounded-lg object-cover border border-slate-200 shrink-0"
                                  />
                                ) : (
                                  <div className="h-10 w-10 rounded-lg bg-slate-100 text-slate-500 flex items-center justify-center shrink-0">
                                    <Package className="h-4 w-4" />
                                  </div>
                                )}
                                <div className="min-w-0">
                                  <div className="font-semibold text-slate-900 truncate">{item.part_name}</div>
                                  <div className="text-[11px] text-slate-500">
                                    {item.unit_price != null ? `₹${Number(item.unit_price).toLocaleString()} each` : "Price N/A"}
                                    {item.available_stock != null ? ` · ${item.available_stock} in stock` : ""}
                                  </div>
                                  {(!item.in_stock || item.exceeds_stock) && (
                                    <div className="text-[11px] font-semibold text-red-600 mt-0.5">
                                      {!item.in_stock
                                        ? "Out of stock"
                                        : `Only ${item.available_stock} available`}
                                    </div>
                                  )}
                                </div>
                              </div>

                              <div className="flex flex-col items-end gap-1.5 shrink-0">
                                <div className="flex items-center gap-1">
                                  <button
                                    type="button"
                                    disabled={cartBusy}
                                    onClick={() => updateCartItemQty(item.id, item.quantity - 1)}
                                    className="rounded-md border border-slate-200 p-1 hover:bg-slate-50 disabled:opacity-40"
                                  >
                                    <Minus className="h-3 w-3" />
                                  </button>
                                  <span className="w-6 text-center font-bold tabular-nums">{item.quantity}</span>
                                  <button
                                    type="button"
                                    disabled={cartBusy || item.quantity >= maxStock}
                                    onClick={() => updateCartItemQty(item.id, item.quantity + 1)}
                                    className="rounded-md border border-slate-200 p-1 hover:bg-slate-50 disabled:opacity-40"
                                  >
                                    <Plus className="h-3 w-3" />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={cartBusy}
                                    onClick={() => removeCartItem(item.id)}
                                    className="ml-1 rounded-md p-1 text-slate-400 hover:text-red-600 hover:bg-red-50"
                                    title="Remove item"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </div>
                                <div className="font-bold text-slate-900 tabular-nums">
                                  ₹{Number(item.line_total || 0).toLocaleString()}
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ))}

                  {/* Cart Checkout Form */}
                  <form id="cart-checkout-form" onSubmit={submitCartCheckout} className="space-y-3 pt-2 border-t border-slate-200 text-xs">
                    <div className="font-bold text-slate-900 text-sm">Checkout Details</div>
                    <div className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        onClick={() => setCartFulfilment("pickup")}
                        className={`rounded-xl border p-2.5 text-left ${
                          cartFulfilment === "pickup"
                            ? "border-slate-900 bg-slate-900 text-white"
                            : "border-slate-200 bg-slate-50"
                        }`}
                      >
                        <div className="font-semibold flex items-center gap-1">
                          <Navigation className="h-3.5 w-3.5" /> Store Pickup
                        </div>
                        <div className={`text-[10px] ${cartFulfilment === "pickup" ? "text-slate-300" : "text-slate-500"}`}>
                          No delivery charge
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setCartFulfilment("courier");
                          if (cartPayment === "cash_on_pickup") setCartPayment("full");
                        }}
                        className={`rounded-xl border p-2.5 text-left ${
                          cartFulfilment === "courier"
                            ? "border-slate-900 bg-slate-900 text-white"
                            : "border-slate-200 bg-slate-50"
                        }`}
                      >
                        <div className="font-semibold flex items-center gap-1">
                          <Truck className="h-3.5 w-3.5" /> Local Delivery
                        </div>
                        <div className={`text-[10px] ${cartFulfilment === "courier" ? "text-slate-300" : "text-slate-500"}`}>
                          Delivered to your address
                        </div>
                      </button>
                    </div>

                    {cartFulfilment === "pickup" ? (
                      <div>
                        <label className="block font-semibold text-slate-700 mb-1">Preferred Pickup Window</label>
                        <input
                          value={cartPickupWindow}
                          onChange={(e) => setCartPickupWindow(e.target.value)}
                          className="w-full rounded-xl border border-slate-200 px-3 py-2"
                        />
                      </div>
                    ) : (
                      <div>
                        <label className="block font-semibold text-slate-700 mb-1">Delivery Address *</label>
                        <input
                          required
                          value={cartDeliveryAddress}
                          onChange={(e) => setCartDeliveryAddress(e.target.value)}
                          className="w-full rounded-xl border border-slate-200 px-3 py-2"
                        />
                      </div>
                    )}

                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block font-semibold text-slate-700 mb-1">Customer / Company</label>
                        <input
                          value={cartCustomerName}
                          onChange={(e) => setCartCustomerName(e.target.value)}
                          className="w-full rounded-xl border border-slate-200 px-3 py-2"
                        />
                      </div>
                      <div>
                        <label className="block font-semibold text-slate-700 mb-1">Contact Phone *</label>
                        <input
                          required
                          value={cartCustomerPhone}
                          onChange={(e) => setCartCustomerPhone(e.target.value)}
                          placeholder="98XXXXXXXX"
                          className="w-full rounded-xl border border-slate-200 px-3 py-2"
                        />
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <div className="font-semibold text-slate-700">Payment Method</div>
                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                        <button
                          type="button"
                          onClick={() => setCartPayment("full")}
                          className={`rounded-xl border p-2 text-left ${
                            cartPayment === "full" ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold" : "border-slate-200"
                          }`}
                        >
                          <div>Full Online</div>
                          <div className="text-[10px] text-slate-500">
                            {paymentMode === "demo" ? "Demo 100%" : "Cashfree 100%"}
                          </div>
                        </button>
                        <button
                          type="button"
                          onClick={() => setCartPayment("partial")}
                          className={`rounded-xl border p-2 text-left ${
                            cartPayment === "partial" ? "border-blue-600 bg-blue-50 text-blue-900 font-semibold" : "border-slate-200"
                          }`}
                        >
                          <div>Partial Advance</div>
                          <div className="text-[10px] text-slate-500">Deposit online</div>
                        </button>
                        {cartFulfilment === "pickup" &&
                          cart.dealer_groups.every((g) => g.accepts_cash_on_pickup) && (
                            <button
                              type="button"
                              onClick={() => setCartPayment("cash_on_pickup")}
                              className={`rounded-xl border p-2 text-left ${
                                cartPayment === "cash_on_pickup"
                                  ? "border-emerald-600 bg-emerald-50 text-emerald-900 font-semibold"
                                  : "border-slate-200"
                              }`}
                            >
                              <div>Cash on Pickup</div>
                              <div className="text-[10px] text-slate-500">Pay at shop</div>
                            </button>
                          )}
                      </div>
                    </div>
                  </form>
                </>
              )}
            </div>

            {cart && cart.items.length > 0 && (
              <div className="border-t border-slate-200 bg-slate-900 text-white p-4 flex items-center justify-between gap-3">
                <div>
                  <div className="text-[11px] text-slate-400">
                    Items Subtotal ({cart.total_units} pcs)
                    {cartFulfilment === "courier" ? " + delivery fee" : ""}
                  </div>
                  <div className="text-lg font-bold tabular-nums">
                    ₹
                    {(
                      Number(cart.subtotal || 0) +
                      (cartFulfilment === "courier"
                        ? cart.dealer_groups.reduce((sum, g) => sum + Number(g.default_delivery_fee || 0), 0)
                        : 0)
                    ).toLocaleString()}
                  </div>
                </div>
                <button
                  type="submit"
                  form="cart-checkout-form"
                  disabled={cartBusy || cart.has_stock_issues}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  <CreditCard className="h-4 w-4" />
                  {cartBusy
                    ? "Placing Orders..."
                    : cartPayment === "cash_on_pickup"
                      ? "Confirm Pickup Orders"
                      : "Checkout & Pay"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Shared Demo Pay Modal when completing cart/orders checkout in Demo mode */}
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
                <span className="text-slate-500">Dealer</span>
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
                onClick={() => setDemoPayOrder(null)}
                disabled={demoPaying}
                className="flex-1 rounded-xl border border-red-200 bg-red-50 py-2.5 text-xs font-semibold text-red-700 hover:bg-red-100"
              >
                Fail
              </button>
              <button
                type="button"
                disabled={demoPaying}
                onClick={async () => {
                  setDemoPaying(true);
                  try {
                    await apiFetch(`/api/v1/orders/${demoPayOrder.id}/demo-pay`, { method: "POST" });
                    setDemoPayOrder(null);
                    setOrdersRefreshKey((k) => k + 1);
                    await loadNotifications();
                  } finally {
                    setDemoPaying(false);
                  }
                }}
                className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 py-2.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                <Check className="h-3.5 w-3.5" />
                {demoPaying ? "Processing..." : "Pay"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
