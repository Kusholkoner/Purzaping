import React, { useCallback, useEffect, useState } from "react";
import { Bell, Database, Factory, LogOut, Search, Store, User, Users } from "lucide-react";
import { apiFetch, hasStoredSession, setAuthSession } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { DealerDashboard } from "./components/DealerDashboard";
import { ProfilePanel } from "./components/ProfilePanel";
import { SellingMarketplace } from "./components/SellingMarketplace";
import { UserWorkspace } from "./components/UserWorkspace";
import { AppNotification, Location } from "./types";

export function App() {
  const [buyerView, setBuyerView] = useState<"find" | "sell" | "profile">("find");
  const [dealerView, setDealerView] = useState<"customers" | "stock" | "profile">("customers");
  const [authRequired, setAuthRequired] = useState(false);
  const [checkingAuth, setCheckingAuth] = useState(true);

  const [userLocation, setUserLocation] = useState<Location>({ lat: 18.6298, lng: 73.7997 });
  const [gpsStatus, setGpsStatus] = useState<"detecting" | "granted" | "manual">("detecting");
  const [companyName, setCompanyName] = useState("My Company");
  const [contactPhone, setContactPhone] = useState("");
  const [userName, setUserName] = useState("Account");
  const [userRole, setUserRole] = useState<"buyer" | "supplier" | "admin">("buyer");
  const [paymentMode, setPaymentMode] = useState<"demo" | "cashfree_sandbox">("cashfree_sandbox");
  const [resumeSid, setResumeSid] = useState<string | null>(null);

  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifOpen, setNotifOpen] = useState(false);

  const detectGps = useCallback(() => {
    if (!navigator.geolocation) {
      setGpsStatus("manual");
      return;
    }
    setGpsStatus("detecting");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setUserLocation({
          lat: Number(pos.coords.latitude.toFixed(5)),
          lng: Number(pos.coords.longitude.toFixed(5)),
        });
        setGpsStatus("granted");
      },
      () => {
        setGpsStatus("manual");
      },
      { enableHighAccuracy: false, timeout: 7000 }
    );
  }, []);

  const loadNotifications = useCallback(async () => {
    try {
      const res = await apiFetch<{ unread_count: number; notifications: AppNotification[] }>("/api/v1/notifications");
      setNotifications(res.notifications || []);
      setUnreadCount(res.unread_count || 0);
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
      if (p.locations?.length && gpsStatus !== "granted") {
        setUserLocation({ lat: p.locations[0].lat, lng: p.locations[0].lng });
      }
      await loadNotifications();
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
    detectGps();
    loadSessionAndProfile();
  }, []);

  useEffect(() => {
    if (authRequired) return;
    const id = setInterval(() => {
      loadNotifications();
    }, 15000);
    return () => clearInterval(id);
  }, [authRequired, loadNotifications]);

  const signOut = () => {
    setAuthSession(null, null);
    setUserName("Account");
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

  if (checkingAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#0B1120] text-white">
        <div className="flex flex-col items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-white text-[#0B1120] flex items-center justify-center font-bold">
            PF
          </div>
          <span className="text-xs uppercase tracking-[0.2em] text-slate-400">Loading PartsFinder</span>
        </div>
      </div>
    );
  }

  if (authRequired) {
    return <AuthScreen fullScreen onAuthenticated={loadSessionAndProfile} />;
  }

  const isDealer = userRole === "supplier";

  const navItems = isDealer
    ? [
        { id: "customers", label: "Customer Management", icon: Users },
        { id: "stock", label: "Stock Management", icon: Database },
        { id: "profile", label: "Profile Management", icon: Store },
      ]
    : [
        { id: "find", label: "Find", icon: Search },
        { id: "sell", label: "Surplus", icon: Factory },
        { id: "profile", label: "Profile", icon: User },
      ];

  const activeTab = isDealer ? dealerView : buyerView;

  return (
    <div className="min-h-screen bg-[#F5F6F8] text-[#111827]">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-slate-900 font-bold text-xs text-white tracking-tighter">
              PF
            </div>
            <div>
              <div className="text-sm font-bold tracking-[0.12em] uppercase text-slate-900">PartsFinder</div>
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
              <div className="absolute right-0 top-12 z-50 w-80 rounded-2xl border border-slate-200 bg-white p-3 shadow-xl space-y-2">
                <div className="flex items-center justify-between border-b pb-2 text-xs">
                  <span className="font-bold text-slate-900">Notifications</span>
                  {unreadCount > 0 && (
                    <button onClick={markAllRead} className="font-semibold text-blue-600 hover:underline">
                      Mark all read
                    </button>
                  )}
                </div>
                <div className="max-h-72 overflow-y-auto space-y-1.5">
                  {notifications.length === 0 ? (
                    <div className="py-4 text-center text-xs text-slate-500">No notifications yet.</div>
                  ) : (
                    notifications.map((n) => (
                      <button
                        key={n.id}
                        onClick={() => markNotifRead(n.id)}
                        className={`w-full text-left rounded-xl p-2.5 text-xs border transition ${
                          n.read ? "border-slate-100 bg-white text-slate-600" : "border-blue-100 bg-blue-50/60 text-slate-900"
                        }`}
                      >
                        <div className="font-semibold">{n.title}</div>
                        <div className="text-[11px] opacity-80 mt-0.5">{n.body}</div>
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
          <DealerDashboard
            userLocation={userLocation}
            activeSection={dealerView}
            onNavigateSection={setDealerView}
          />
        ) : (
          <>
            {buyerView === "find" && (
              <UserWorkspace
                userLocation={userLocation}
                gpsStatus={gpsStatus}
                onRequestGps={detectGps}
                onLocationChange={setUserLocation}
                companyName={companyName}
                contactPhone={contactPhone}
                paymentMode={paymentMode}
                resumeSessionId={resumeSid}
                onClearResume={() => setResumeSid(null)}
                onOrderOrNotificationChange={loadNotifications}
              />
            )}
            {buyerView === "sell" && (
              <SellingMarketplace
                userLocation={userLocation}
                companyName={companyName}
                contactPhone={contactPhone}
              />
            )}
            {buyerView === "profile" && (
              <ProfilePanel
                paymentMode={paymentMode}
                onResumeSession={(sid) => {
                  setResumeSid(sid);
                  setBuyerView("find");
                }}
                onLocationUpdate={setUserLocation}
                onProfileSaved={(c, p) => {
                  if (c) setCompanyName(c);
                  if (p) setContactPhone(p);
                }}
              />
            )}
          </>
        )}
      </main>
    </div>
  );
}

export default App;
