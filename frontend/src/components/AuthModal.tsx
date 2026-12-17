import React, { useState } from "react";
import { Building2, LogIn, UserPlus, X } from "lucide-react";
import { apiFetch, setAuthSession } from "../api";

interface Props {
  open: boolean;
  onClose: () => void;
  onAuthenticated: () => void;
}

export const AuthModal: React.FC<Props> = ({ open, onClose, onAuthenticated }) => {
  const [tab, setTab] = useState<"login" | "register">("register");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("+91 ");
  const [role, setRole] = useState<"buyer" | "supplier">("buyer");
  const [companyName, setCompanyName] = useState("");
  const [companyAddress, setCompanyAddress] = useState("Bhosari MIDC, Pune");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  if (!open) return null;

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
        setAuthSession(res.auth_mode === "supabase" ? res.access_token : null, res.dev_user_id || null);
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
        setAuthSession(res.auth_mode === "supabase" ? res.access_token : null, res.dev_user_id || null);
      }
      onAuthenticated();
      onClose();
    } catch (err: any) {
      setError(err.message || "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-2xl bg-white shadow-2xl border border-slate-200 overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4 bg-slate-50">
          <div className="flex items-center gap-2">
            <Building2 className="h-5 w-5 text-blue-600" />
            <h2 className="font-semibold text-slate-900">Account &amp; Company Onboarding</h2>
          </div>
          <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex border-b border-slate-100 text-sm font-medium">
          <button
            onClick={() => setTab("register")}
            className={`flex-1 py-2.5 flex items-center justify-center gap-1.5 ${
              tab === "register" ? "border-b-2 border-blue-600 text-blue-600 bg-blue-50/40" : "text-slate-500"
            }`}
          >
            <UserPlus className="h-4 w-4" /> Register
          </button>
          <button
            onClick={() => setTab("login")}
            className={`flex-1 py-2.5 flex items-center justify-center gap-1.5 ${
              tab === "login" ? "border-b-2 border-blue-600 text-blue-600 bg-blue-50/40" : "text-slate-500"
            }`}
          >
            <LogIn className="h-4 w-4" /> Sign In
          </button>
        </div>

        <form onSubmit={submit} className="p-5 space-y-3">
          {error && <div className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700 border border-red-200">{error}</div>}

          {tab === "register" && (
            <>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Account Type</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setRole("buyer")}
                    className={`rounded-lg border px-3 py-2 text-xs font-semibold ${
                      role === "buyer" ? "border-blue-600 bg-blue-50 text-blue-700" : "border-slate-200 text-slate-600"
                    }`}
                  >
                    Factory / Buyer
                  </button>
                  <button
                    type="button"
                    onClick={() => setRole("supplier")}
                    className={`rounded-lg border px-3 py-2 text-xs font-semibold ${
                      role === "supplier" ? "border-emerald-600 bg-emerald-50 text-emerald-700" : "border-slate-200 text-slate-600"
                    }`}
                  >
                    Dealer / Shop Manager
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Full Name</label>
                  <input
                    required
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Rajesh Patil"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Phone</label>
                  <input
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    placeholder="+91 98220 12345"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
                  />
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Company / Shop Name</label>
                <input
                  value={companyName}
                  onChange={(e) => setCompanyName(e.target.value)}
                  placeholder="XYZ Manufacturing Pvt Ltd"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Industrial Area / Address</label>
                <input
                  value={companyAddress}
                  onChange={(e) => setCompanyAddress(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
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
              placeholder="manager@factory.in"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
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
              placeholder="Min 6 characters"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-xl bg-blue-600 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {loading ? "Processing..." : tab === "register" ? "Create Account & Continue" : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
};
