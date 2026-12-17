import React, { useState } from "react";
import { ArrowRight, Building2, CheckCircle2, MapPin, ShieldCheck, Store, X } from "lucide-react";
import { apiFetch, setAuthSession } from "../api";

interface Props {
  fullScreen?: boolean;
  onClose?: () => void;
  onAuthenticated: () => void;
}

export const AuthScreen: React.FC<Props> = ({
  fullScreen = false,
  onClose,
  onAuthenticated,
}) => {
  const [tab, setTab] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("+91 ");
  const [role, setRole] = useState<"buyer" | "supplier">("buyer");
  const [companyName, setCompanyName] = useState("");
  const [companyAddress, setCompanyAddress] = useState("Bhosari MIDC, Pune");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (tab === "login") {
        const res = await apiFetch<any>("/api/v1/auth/login", {
          method: "POST",
          body: JSON.stringify({ email, password }),
        });
        setAuthSession(res.access_token || null, res.dev_user_id || null);
      } else {
        const res = await apiFetch<any>("/api/v1/auth/register", {
          method: "POST",
          body: JSON.stringify({
            email,
            password,
            full_name: fullName,
            phone,
            role,
            company_name: companyName || undefined,
            company_address: companyAddress || undefined,
            lat: 18.6298,
            lng: 73.7997,
          }),
        });
        setAuthSession(res.access_token || null, res.dev_user_id || null);
      }
      onAuthenticated();
      onClose?.();
    } catch (err: any) {
      setError(err.message || "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  const formCard = (
    <div className="w-full max-w-md mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
            PartsFinder Account
          </p>
          <h2 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
            {tab === "login" ? "Sign In" : "Create Account"}
          </h2>
        </div>
        {!fullScreen && onClose && (
          <button
            onClick={onClose}
            className="rounded-full p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-800 transition"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      <div className="grid grid-cols-2 rounded-xl bg-slate-100 p-1 mb-6">
        <button
          type="button"
          onClick={() => {
            setTab("login");
            setError(null);
          }}
          className={`rounded-lg py-2 text-xs font-semibold transition ${
            tab === "login" ? "bg-white text-slate-900 shadow-xs" : "text-slate-500 hover:text-slate-800"
          }`}
        >
          Sign In
        </button>
        <button
          type="button"
          onClick={() => {
            setTab("register");
            setError(null);
          }}
          className={`rounded-lg py-2 text-xs font-semibold transition ${
            tab === "register" ? "bg-white text-slate-900 shadow-xs" : "text-slate-500 hover:text-slate-800"
          }`}
        >
          Create Account
        </button>
      </div>

      <form onSubmit={submit} className="space-y-4">
        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
            {error}
          </div>
        )}

        {tab === "register" && (
          <>
            <div>
              <label className="block text-[11px] font-semibold uppercase tracking-[0.1em] text-slate-500 mb-1.5">
                Dashboard Role
              </label>
              <div className="grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  onClick={() => setRole("buyer")}
                  className={`rounded-xl border px-3 py-2.5 text-left transition ${
                    role === "buyer"
                      ? "border-slate-900 bg-slate-900 text-white"
                      : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Building2 className="h-3.5 w-3.5" /> Company User
                  </div>
                  <div className={`text-[10px] mt-0.5 ${role === "buyer" ? "text-slate-300" : "text-slate-500"}`}>
                    Find parts, compare &amp; order
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => setRole("supplier")}
                  className={`rounded-xl border px-3 py-2.5 text-left transition ${
                    role === "supplier"
                      ? "border-slate-900 bg-slate-900 text-white"
                      : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Store className="h-3.5 w-3.5" /> Dealership
                  </div>
                  <div className={`text-[10px] mt-0.5 ${role === "supplier" ? "text-slate-300" : "text-slate-500"}`}>
                    Customers, CSV stock &amp; KYC
                  </div>
                </button>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Full Name</label>
                <input
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Rajesh Kulkarni"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Phone / WhatsApp</label>
                <input
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+91 98220 12345"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">
                {role === "supplier" ? "Dealership / Shop Name *" : "Company Name"}
              </label>
              <input
                required={role === "supplier"}
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
                placeholder={role === "supplier" ? "Apex Auto Spares Center" : "Bharat Precision Pvt Ltd"}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Address</label>
              <input
                value={companyAddress}
                onChange={(e) => setCompanyAddress(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
              />
            </div>
          </>
        )}

        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Email</label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="ops@company.in"
            className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
          />
        </div>

        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Password</label>
          <input
            type="password"
            required
            minLength={6}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Minimum 6 characters"
            className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm focus:border-slate-900 focus:bg-white focus:outline-none transition"
          />
        </div>

        <button
          type="submit"
          disabled={loading}
          className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-blue-600 py-3 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50 transition shadow-xs"
        >
          {loading ? "Authenticating..." : tab === "login" ? "Sign In" : "Create Account"}
          <ArrowRight className="h-4 w-4" />
        </button>
      </form>
    </div>
  );

  if (!fullScreen) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
        <div className="w-full max-w-md rounded-2xl bg-white p-7 shadow-2xl border border-slate-200">
          {formCard}
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen grid grid-cols-1 lg:grid-cols-12 bg-white">
      <div className="lg:col-span-6 bg-[#0B1120] text-white p-8 lg:p-14 flex flex-col justify-between relative overflow-hidden">
        <div
          className="pointer-events-none absolute -top-24 -right-24 h-96 w-96 rounded-full opacity-25 blur-3xl"
          style={{ background: "radial-gradient(circle, #2563EB 0%, transparent 70%)" }}
        />
        <div className="relative z-10 flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-white text-[#0B1120] font-bold text-sm tracking-tighter">
            PF
          </div>
          <span className="text-sm font-semibold tracking-[0.22em] uppercase">PartsFinder</span>
        </div>

        <div className="relative z-10 my-12 space-y-6 max-w-lg">
          <h1 className="text-4xl lg:text-5xl font-bold tracking-tight leading-[1.08]">
            Car &amp; Spare Parts.
            <br />
            <span className="text-slate-400">Found Within 5 km.</span>
          </h1>
          <p className="text-sm text-slate-400 leading-relaxed">
            Locate verified local shops, compare multi-shop quotes side by side, check stock instantly on WhatsApp,
            and complete pickup or delivery orders with Cashfree checkout and real-time tracking.
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-5 border-t border-white/10">
            <div className="space-y-1">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <MapPin className="h-3.5 w-3.5 text-blue-400" /> 5 km Discovery
              </div>
              <p className="text-[11px] text-slate-400">Auto GPS + verified shop maps</p>
            </div>
            <div className="space-y-1">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <Store className="h-3.5 w-3.5 text-blue-400" /> Quote &amp; Compare
              </div>
              <p className="text-[11px] text-slate-400">WhatsApp availability &amp; side-by-side matrix</p>
            </div>
            <div className="space-y-1">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <ShieldCheck className="h-3.5 w-3.5 text-blue-400" /> Verified &amp; Track
              </div>
              <p className="text-[11px] text-slate-400">Cashfree checkout, QR pickup &amp; timeline</p>
            </div>
          </div>
        </div>

        <div className="relative z-10 flex items-center gap-4 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" /> KYC Verified Shops
          </span>
          <span>·</span>
          <span>Dedicated Company &amp; Dealership Portals</span>
        </div>
      </div>

      <div className="lg:col-span-6 flex items-center justify-center p-8 lg:p-14 bg-white">
        {formCard}
      </div>
    </div>
  );
};
