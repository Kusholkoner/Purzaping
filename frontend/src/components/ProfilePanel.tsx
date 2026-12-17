import React, { useEffect, useState } from "react";
import { Heart, History, MapPin, Save, Trash2, UserCheck } from "lucide-react";
import { apiFetch } from "../api";
import { Location } from "../types";
import { OrdersPanel } from "./OrdersPanel";
import { VerifiedBadge } from "./PickupQrCode";

interface Props {
  paymentMode?: "demo" | "cashfree_sandbox";
  onResumeSession: (sessionId: string) => void;
  onLocationUpdate: (loc: Location) => void;
  onProfileSaved: (companyName: string, phone: string) => void;
  onOrderOrNotificationChange?: () => void;
}

export const ProfilePanel: React.FC<Props> = ({
  paymentMode,
  onResumeSession,
  onLocationUpdate,
  onProfileSaved,
  onOrderOrNotificationChange,
}) => {
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [companyAddress, setCompanyAddress] = useState("");
  const [locations, setLocations] = useState<any[]>([]);
  const [sessions, setSessions] = useState<any[]>([]);
  const [favorites, setFavorites] = useState<any[]>([]);
  const [locLabel, setLocLabel] = useState("Main Office");
  const [lat, setLat] = useState(18.6298);
  const [lng, setLng] = useState(73.7997);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  const load = async () => {
    try {
      const [p, s, fav] = await Promise.all([
        apiFetch<any>("/api/v1/profile"),
        apiFetch<any>("/api/v1/profile/sessions"),
        apiFetch<{ favorites: any[] }>("/api/v1/quotations/favorites/mine").catch(() => ({ favorites: [] })),
      ]);
      setFullName(p.user?.full_name || "");
      setPhone(p.user?.phone || "");
      setCompanyName(p.company?.name || "");
      setCompanyAddress(p.company?.address || "");
      setLocations(p.locations || []);
      setSessions(s.sessions || []);
      setFavorites(fav.favorites || []);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    load();
  }, []);

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    await apiFetch("/api/v1/profile", {
      method: "PUT",
      body: JSON.stringify({
        full_name: fullName || undefined,
        phone: phone || undefined,
        company_name: companyName || undefined,
        company_address: companyAddress || undefined,
      }),
    });
    onProfileSaved(companyName, phone);
    setSavedMsg("Profile updated.");
    await load();
  };

  const addLocation = async (e: React.FormEvent) => {
    e.preventDefault();
    await apiFetch("/api/v1/profile/locations", {
      method: "POST",
      body: JSON.stringify({ label: locLabel, lat: Number(lat), lng: Number(lng) }),
    });
    onLocationUpdate({ lat: Number(lat), lng: Number(lng) });
    setSavedMsg("Location saved and set active.");
    await load();
  };

  const removeFavorite = async (quotationId: string) => {
    await apiFetch(`/api/v1/quotations/${quotationId}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorite: false }),
    });
    await load();
  };

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <div className="flex items-center gap-2">
            <UserCheck className="h-5 w-5 text-blue-600" />
            <h2 className="font-bold text-slate-900">Account &amp; Company Profile</h2>
          </div>
          {savedMsg && <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-800">{savedMsg}</div>}
          <form onSubmit={saveProfile} className="space-y-3 text-sm">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">Full Name</label>
                <input value={fullName} onChange={(e) => setFullName(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">Phone / WhatsApp</label>
                <input value={phone} onChange={(e) => setPhone(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Company Name</label>
              <input value={companyName} onChange={(e) => setCompanyName(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Primary Address</label>
              <input value={companyAddress} onChange={(e) => setCompanyAddress(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <button type="submit" className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700">
              <Save className="h-3.5 w-3.5" /> Save Profile
            </button>
          </form>

          <div className="border-t border-slate-100 pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Saved Locations</h3>
            <form onSubmit={addLocation} className="grid grid-cols-4 gap-2 text-xs mb-3">
              <input value={locLabel} onChange={(e) => setLocLabel(e.target.value)} placeholder="Label" className="col-span-2 rounded-xl border border-slate-200 px-2.5 py-1.5" />
              <input type="number" step="0.0001" value={lat} onChange={(e) => setLat(Number(e.target.value))} className="rounded-xl border border-slate-200 px-2 py-1.5" />
              <input type="number" step="0.0001" value={lng} onChange={(e) => setLng(Number(e.target.value))} className="rounded-xl border border-slate-200 px-2 py-1.5" />
              <button type="submit" className="col-span-4 rounded-xl bg-slate-900 py-2 font-semibold text-white hover:bg-slate-800">
                Save &amp; Use Location
              </button>
            </form>
            <div className="space-y-1.5">
              {locations.map((l) => (
                <button
                  key={l.id}
                  onClick={() => onLocationUpdate({ lat: l.lat, lng: l.lng })}
                  className="w-full flex items-center justify-between rounded-xl border border-slate-200 px-3 py-2 text-xs hover:bg-slate-50"
                >
                  <span className="flex items-center gap-1.5 font-medium"><MapPin className="h-3.5 w-3.5 text-blue-600" /> {l.label}</span>
                  <span className="text-slate-500 tabular-nums">{l.lat.toFixed(4)}, {l.lng.toFixed(4)}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
            <div className="flex items-center gap-2">
              <Heart className="h-5 w-5 text-rose-500" />
              <h2 className="font-bold text-slate-900">Shortlisted Quotes ({favorites.length})</h2>
            </div>
            {favorites.length === 0 ? (
              <p className="text-xs text-slate-500">Shortlist quotes during comparison to save them here.</p>
            ) : (
              <div className="space-y-2 max-h-56 overflow-y-auto">
                {favorites.map((f) => (
                  <div key={f.id} className="rounded-xl border border-slate-200 p-3 flex items-center justify-between gap-2 text-xs">
                    <div>
                      <div className="flex items-center gap-1.5 font-semibold text-slate-900">
                        {f.supplier_name || "Shop"}
                        <VerifiedBadge verified={f.verified_supplier} compact />
                      </div>
                      <div className="text-slate-600">
                        {f.part_name || "Part"} · {f.unit_price != null ? `₹${f.unit_price}/unit` : "Price N/A"} · {f.condition || "new"}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() => onResumeSession(f.session_id)}
                        className="rounded-lg bg-blue-50 px-2.5 py-1 font-semibold text-blue-700 hover:bg-blue-100"
                      >
                        Open
                      </button>
                      <button
                        onClick={() => removeFavorite(f.id)}
                        className="rounded-lg p-1 text-slate-400 hover:text-red-600"
                        title="Remove from shortlist"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
            <div className="flex items-center gap-2">
              <History className="h-5 w-5 text-blue-600" />
              <h2 className="font-bold text-slate-900">Recent Searches ({sessions.length})</h2>
            </div>
            <div className="space-y-2 max-h-56 overflow-y-auto">
              {sessions.length === 0 ? (
                <p className="text-xs text-slate-500">No search sessions yet.</p>
              ) : (
                sessions.map((s) => (
                  <div key={s.id} className="flex items-center justify-between rounded-xl border border-slate-200 p-3 text-xs">
                    <div>
                      <div className="font-semibold text-slate-900">{s.part_request?.part_name || "Part Search"}</div>
                      <div className="text-slate-500">{s.state.replace(/_/g, " ")} · {s.radius_km || 5} km</div>
                    </div>
                    <button
                      onClick={() => onResumeSession(s.id)}
                      className="rounded-lg bg-blue-50 px-3 py-1.5 font-semibold text-blue-700 hover:bg-blue-100"
                    >
                      Resume
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Order History & Live Tracking */}
      <OrdersPanel
        paymentMode={paymentMode}
        customerPhone={phone}
        onOrderOrNotificationChange={onOrderOrNotificationChange}
      />
    </div>
  );
};
