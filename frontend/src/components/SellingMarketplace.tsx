import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  Factory,
  Inbox,
  Lock,
  MapPin,
  MessageCircle,
  PackageCheck,
  PackagePlus,
  PauseCircle,
  Phone,
  PlayCircle,
  Search,
  Send,
  Truck,
  X,
} from "lucide-react";
import { apiFetch } from "../api";
import { CompanyListing, Location } from "../types";
import { buildWhatsappLink } from "./PickupQrCode";

interface Props {
  userLocation: Location;
  companyName: string;
  contactPhone: string;
}

interface ListingContactDetails {
  listing_id?: string;
  inquiry_id?: string;
  authorized?: boolean;
  company_name?: string | null;
  phone?: string | null;
  contact_email?: string | null;
  business_location?: string | null;
  address?: string | null;
  tel_url?: string | null;
  whatsapp_link?: string | null;
  part_name?: string | null;
  message?: string | null;
  is_inquiry_unlocked?: boolean;
}

export const SellingMarketplace: React.FC<Props> = ({ userLocation, companyName, contactPhone }) => {
  const [activeTab, setActiveTab] = useState<"marketplace" | "my_listings">("marketplace");
  const [listings, setListings] = useState<CompanyListing[]>([]);
  const [myListings, setMyListings] = useState<CompanyListing[]>([]);
  const [received, setReceived] = useState<any[]>([]);
  const [sent, setSent] = useState<any[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  const [partName, setPartName] = useState("");
  const [modelNumber, setModelNumber] = useState("");
  const [manufacturer, setManufacturer] = useState("");
  const [condition, setCondition] = useState<"new" | "used" | "surplus" | "refurbished">("used");
  const [quantity, setQuantity] = useState(1);
  const [unitPrice, setUnitPrice] = useState(1500);
  const [address, setAddress] = useState("Bhosari MIDC, Pune");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<"public" | "private">("public");
  const [allowDirectContact, setAllowDirectContact] = useState(true);
  const [contactEmail, setContactEmail] = useState("");

  const [activeListing, setActiveListing] = useState<CompanyListing | null>(null);
  const [inqQty, setInqQty] = useState(1);
  const [fulfilment, setFulfilment] = useState<"courier" | "pickup">("courier");
  const [deliveryAddr, setDeliveryAddr] = useState("");
  const [inqMessage, setInqMessage] = useState("");

  const [contactLoadingId, setContactLoadingId] = useState<string | null>(null);
  const [sellerContactModal, setSellerContactModal] = useState<ListingContactDetails | null>(null);
  const partNameInputRef = React.useRef<HTMLInputElement | null>(null);

  const loadAll = async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (query.trim()) qs.set("q", query.trim());
      qs.set("lat", String(userLocation.lat));
      qs.set("lng", String(userLocation.lng));
      qs.set("radius_km", "50");

      const mineQs = new URLSearchParams();
      mineQs.set("mine", "true");
      mineQs.set("lat", String(userLocation.lat));
      mineQs.set("lng", String(userLocation.lng));

      const [listRes, mineRes, inqRes] = await Promise.all([
        apiFetch<{ listings: CompanyListing[] }>(`/api/v1/selling/listings?${qs.toString()}`),
        apiFetch<{ listings: CompanyListing[] }>(`/api/v1/selling/listings?${mineQs.toString()}`),
        apiFetch<{ received: any[]; sent: any[] }>("/api/v1/selling/my-inquiries"),
      ]);
      setListings(listRes.listings || []);
      setMyListings(mineRes.listings || []);
      setReceived(inqRes.received || []);
      setSent(inqRes.sent || []);
    } catch (e: any) {
      setNotice(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, [userLocation.lat, userLocation.lng]);

  const publishListing = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(null);
    try {
      await apiFetch("/api/v1/selling/listings", {
        method: "POST",
        body: JSON.stringify({
          company_name: companyName || "My Company",
          contact_phone: contactPhone || undefined,
          contact_email: contactEmail.trim() || undefined,
          allow_direct_contact: allowDirectContact,
          part_name: partName,
          model_number: modelNumber || undefined,
          manufacturer: manufacturer || undefined,
          condition,
          quantity: Number(quantity),
          unit_price: Number(unitPrice),
          description: description || undefined,
          lat: userLocation.lat,
          lng: userLocation.lng,
          address,
          visibility,
        }),
      });
      setPartName("");
      setModelNumber("");
      setManufacturer("");
      setDescription("");
      setVisibility("public");
      setActiveTab("my_listings");
      setNotice(
        visibility === "public"
          ? "Surplus listing published to the public marketplace."
          : "Private surplus listing saved under My Listings."
      );
      await loadAll();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const patchMyListing = async (
    listingId: string,
    patch: Partial<{ status: "active" | "paused" | "sold"; visibility: "public" | "private" }>
  ) => {
    setNotice(null);
    try {
      await apiFetch(`/api/v1/selling/listings/${listingId}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      await loadAll();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const submitInquiry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeListing) return;
    try {
      await apiFetch(`/api/v1/selling/listings/${activeListing.id}/inquire`, {
        method: "POST",
        body: JSON.stringify({
          buyer_company: companyName || "Buyer Company",
          buyer_phone: contactPhone || undefined,
          quantity: Number(inqQty),
          fulfilment_type: fulfilment,
          delivery_address: fulfilment === "courier" ? deliveryAddr : undefined,
          message: inqMessage || undefined,
        }),
      });
      setActiveListing(null);
      setInqMessage("");
      setDeliveryAddr("");
      setNotice(`Purchase request sent to ${activeListing.company_name}. You can track status under My Sent Requests.`);
      await loadAll();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const updateInqStatus = async (id: string, status: "accepted" | "declined" | "completed") => {
    try {
      await apiFetch(`/api/v1/selling/inquiries/${id}/status`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
      setNotice(`Request marked as ${status}.`);
      await loadAll();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const handleOpenListingContact = async (item: CompanyListing) => {
    setContactLoadingId(item.id);
    setNotice(null);
    try {
      const res = await apiFetch<ListingContactDetails>(`/api/v1/selling/listings/${item.id}/contact`);
      setSellerContactModal({
        ...res,
        part_name: res.part_name || item.part_name,
        is_inquiry_unlocked: false,
      });
    } catch (err: any) {
      setNotice(err.message || "Unable to fetch seller contact details.");
    } finally {
      setContactLoadingId(null);
    }
  };

  const handleContactSeller = async (inq: any) => {
    setContactLoadingId(inq.id);
    setNotice(null);
    try {
      const res = await apiFetch<ListingContactDetails>(`/api/v1/selling/inquiries/${inq.id}/contact`);
      setSellerContactModal({
        ...res,
        authorized: true,
        part_name: inq.listing?.part_name || "Surplus Part",
        is_inquiry_unlocked: true,
      });
    } catch (err: any) {
      setNotice(err.message || "Unable to fetch seller contact.");
    } finally {
      setContactLoadingId(null);
    }
  };

  const openDialer = (phone: string) => {
    const clean = phone.replace(/[^\d+]/g, "");
    if (!clean) return;
    window.open(`tel:${clean}`, "_self");
  };

  const openWhatsapp = (phone: string, company?: string | null, part?: string | null) => {
    const url = buildWhatsappLink(
      phone,
      `Hi ${company || "Seller"}, following up on my accepted PartsFinder surplus inquiry for ${part || "spare parts"}.`
    );
    if (url) {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  };

  const myActiveCount = myListings.filter((l) => l.status === "active").length;
  const pendingReceivedCount = received.filter((r) => r.status === "pending").length;
  const acceptedSentCount = sent.filter((s) => s.status === "accepted" || s.status === "completed").length;

  return (
    <div className="space-y-5">
      {notice && (
        <div className="rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs text-blue-900 flex items-center justify-between">
          <span>{notice}</span>
          <button onClick={() => setNotice(null)} className="font-semibold underline ml-4 shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {/* Stat Tiles */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <button
          type="button"
          onClick={() => setActiveTab("my_listings")}
          className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">My Active Listings</span>
            <PackageCheck className="h-4 w-4 text-blue-600" />
          </div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900 tabular-nums">{myActiveCount}</span>
            <span className="text-[11px] text-slate-500">{myListings.length} total posted</span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("my_listings")}
          className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">Inquiries Received</span>
            <Inbox className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900 tabular-nums">{received.length}</span>
            <span className="text-[11px] text-slate-500">
              {pendingReceivedCount > 0 ? `${pendingReceivedCount} pending review` : "All caught up"}
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("marketplace")}
          className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">Inquiries Sent</span>
            <Send className="h-4 w-4 text-slate-700" />
          </div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900 tabular-nums">{sent.length}</span>
            <span className="text-[11px] text-slate-500">
              {acceptedSentCount > 0 ? `${acceptedSentCount} accepted` : "Awaiting seller acceptance"}
            </span>
          </div>
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Left: List Surplus Part Form */}
        <div className="lg:col-span-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center gap-2 mb-4">
            <PackagePlus className="h-5 w-5 text-blue-600" />
            <h2 className="font-bold text-slate-900">List Surplus Part</h2>
          </div>
          <form onSubmit={publishListing} className="space-y-3 text-sm">
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Part Name *</label>
              <input
                ref={partNameInputRef}
                required
                value={partName}
                onChange={(e) => setPartName(e.target.value)}
                placeholder="e.g. Car Turbocharger Assembly"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm focus:border-blue-600 focus:outline-none"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Model No.</label>
                <input
                  value={modelNumber}
                  onChange={(e) => setModelNumber(e.target.value)}
                  placeholder="TB-15D"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Brand</label>
                <input
                  value={manufacturer}
                  onChange={(e) => setManufacturer(e.target.value)}
                  placeholder="Bosch / Garrett"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Qty</label>
                <input
                  type="number"
                  min={1}
                  value={quantity}
                  onChange={(e) => setQuantity(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Price (₹)</label>
                <input
                  type="number"
                  min={0}
                  value={unitPrice}
                  onChange={(e) => setUnitPrice(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Condition</label>
                <select
                  value={condition}
                  onChange={(e) => setCondition(e.target.value as any)}
                  className="w-full rounded-xl border border-slate-200 px-2 py-2 bg-white text-sm"
                >
                  <option value="new">New</option>
                  <option value="used">Used</option>
                  <option value="surplus">Surplus</option>
                  <option value="refurbished">Refurbished</option>
                </select>
              </div>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Business Contact Email (optional)</label>
              <input
                type="email"
                value={contactEmail}
                onChange={(e) => setContactEmail(e.target.value)}
                placeholder="sales@company.in"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Pickup Address</label>
              <input
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
              <p className="text-[11px] text-slate-400 mt-1">
                Exact street address stays private until you accept a Request to Buy.
              </p>
            </div>
            <label className="flex items-start gap-2 rounded-xl border border-slate-200 bg-slate-50/70 p-2.5 text-xs cursor-pointer">
              <input
                type="checkbox"
                checked={allowDirectContact}
                onChange={(e) => setAllowDirectContact(e.target.checked)}
                className="mt-0.5"
              />
              <span className="text-slate-700">
                Allow buyers to view authorized business phone/email via <strong>Contact Details</strong> to negotiate price, quantity &amp; condition
              </span>
            </label>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Visibility</label>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => setVisibility("public")}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-xl border py-2 font-semibold transition ${
                    visibility === "public"
                      ? "border-blue-600 bg-blue-50 text-blue-800"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  <Eye className="h-3.5 w-3.5" /> Public
                </button>
                <button
                  type="button"
                  onClick={() => setVisibility("private")}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-xl border py-2 font-semibold transition ${
                    visibility === "private"
                      ? "border-slate-900 bg-slate-900 text-white"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  <EyeOff className="h-3.5 w-3.5" /> Private
                </button>
              </div>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Notes</label>
              <textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Tested working, OEM surplus..."
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </div>
            <button
              type="submit"
              className="w-full rounded-xl bg-slate-900 py-2.5 text-xs font-semibold text-white hover:bg-slate-800 transition"
            >
              Publish Surplus Listing
            </button>
          </form>
        </div>

        {/* Right: Tabbed Marketplace & My Listings */}
        <div className="lg:col-span-8 space-y-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
            {/* Tabs + Search */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <div className="inline-flex rounded-xl bg-slate-100 p-1">
                <button
                  type="button"
                  onClick={() => setActiveTab("marketplace")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                    activeTab === "marketplace"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Factory className="h-3.5 w-3.5 text-blue-600" />
                  Marketplace
                  <span className="rounded-full bg-slate-200/70 px-1.5 py-0.5 text-[10px] tabular-nums">
                    {listings.length}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab("my_listings")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                    activeTab === "my_listings"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <PackageCheck className="h-3.5 w-3.5 text-emerald-600" />
                  My Listings
                  <span className="rounded-full bg-slate-200/70 px-1.5 py-0.5 text-[10px] tabular-nums">
                    {myListings.length}
                  </span>
                  {pendingReceivedCount > 0 && (
                    <span className="h-2 w-2 rounded-full bg-amber-500" title="Pending inquiries" />
                  )}
                </button>
              </div>

              {activeTab === "marketplace" && (
                <div className="flex gap-2 w-full sm:w-auto">
                  <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        loadAll();
                      }
                    }}
                    placeholder="Search surplus parts, brand..."
                    className="flex-1 sm:w-56 rounded-xl border border-slate-200 px-3 py-1.5 text-xs focus:border-blue-600 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={loadAll}
                    className="inline-flex items-center gap-1 rounded-xl bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    <Search className="h-3.5 w-3.5" /> Search
                  </button>
                </div>
              )}
            </div>

            {loading ? (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3" aria-label="Loading surplus listings">
                {[0, 1, 2, 3].map((i) => (
                  <div key={i} className="rounded-xl border border-slate-200 p-4 animate-pulse space-y-3">
                    <div className="h-4 w-40 rounded bg-slate-200" />
                    <div className="h-3 w-56 rounded bg-slate-100" />
                    <div className="flex justify-between pt-2">
                      <div className="h-5 w-24 rounded bg-slate-200" />
                      <div className="h-5 w-16 rounded bg-slate-100" />
                    </div>
                    <div className="h-8 w-full rounded-xl bg-slate-200" />
                  </div>
                ))}
              </div>
            ) : activeTab === "marketplace" ? (
              listings.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center space-y-3">
                  <Factory className="h-8 w-8 text-slate-300 mx-auto" />
                  <div className="text-sm font-semibold text-slate-800">
                    No public surplus listings match right now
                  </div>
                  <p className="text-xs text-slate-500 max-w-md mx-auto">
                    {query.trim()
                      ? `No nearby company listings matched "${query.trim()}". Clear the filter to browse all surplus parts within 50 km.`
                      : "Other companies have not posted surplus inventory nearby yet. Your own listings appear under My Listings."}
                  </p>
                  <div className="flex flex-wrap justify-center gap-2 pt-1">
                    {query.trim() && (
                      <button
                        type="button"
                        onClick={() => {
                          setQuery("");
                          setTimeout(loadAll, 0);
                        }}
                        className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        Clear Search
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => partNameInputRef.current?.focus()}
                      className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                    >
                      Post Your Surplus Part
                    </button>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {listings.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-xl border border-slate-200 p-4 hover:border-blue-300 transition flex flex-col justify-between gap-3"
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <h3 className="font-semibold text-slate-900 truncate">{item.part_name}</h3>
                            <p className="text-xs text-slate-500 truncate">
                              {item.company_name} · {item.manufacturer || "Generic"}{" "}
                              {item.model_number ? `· ${item.model_number}` : ""}
                            </p>
                          </div>
                          <span className="shrink-0 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium capitalize text-slate-700">
                            {item.condition}
                          </span>
                        </div>
                        {item.description && (
                          <p className="mt-2 text-xs text-slate-600 line-clamp-2">{item.description}</p>
                        )}
                      </div>

                      <div className="space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span className="font-bold text-slate-900 text-sm tabular-nums">
                            ₹{Number(item.unit_price).toLocaleString()}{" "}
                            <span className="font-normal text-slate-500">/ unit · {item.quantity} avail</span>
                          </span>
                          {item.distance_band && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
                              <MapPin className="h-3 w-3 text-blue-600" /> {item.distance_band}
                            </span>
                          )}
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <button
                            type="button"
                            onClick={() => handleOpenListingContact(item)}
                            disabled={contactLoadingId === item.id}
                            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50 transition disabled:opacity-50"
                          >
                            <Phone className="h-3.5 w-3.5 text-emerald-600" />
                            {contactLoadingId === item.id ? "Loading..." : "Contact Details"}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setActiveListing(item);
                              setInqQty(1);
                              setFulfilment("courier");
                            }}
                            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700 transition"
                          >
                            <Truck className="h-3.5 w-3.5" /> Request to Buy
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )
            ) : myListings.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center space-y-3">
                <PackagePlus className="h-8 w-8 text-slate-300 mx-auto" />
                <div className="text-sm font-semibold text-slate-800">You have no surplus listings yet</div>
                <p className="text-xs text-slate-500 max-w-md mx-auto">
                  List unused or overstock spare parts using the form on the left. Your contact details remain masked until you accept an incoming buyer inquiry.
                </p>
                <button
                  type="button"
                  onClick={() => partNameInputRef.current?.focus()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  <PackagePlus className="h-3.5 w-3.5" /> Create First Listing
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                {myListings.map((item) => {
                  const vis = item.visibility || "public";
                  return (
                    <div
                      key={item.id}
                      className="rounded-xl border border-slate-200 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="font-semibold text-slate-900 text-sm truncate">{item.part_name}</h3>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                              item.status === "active"
                                ? "bg-emerald-100 text-emerald-800"
                                : item.status === "paused"
                                  ? "bg-amber-100 text-amber-800"
                                  : "bg-slate-200 text-slate-700"
                            }`}
                          >
                            {item.status}
                          </span>
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              vis === "public"
                                ? "bg-blue-50 text-blue-700 border border-blue-200"
                                : "bg-slate-100 text-slate-700 border border-slate-200"
                            }`}
                          >
                            {vis === "public" ? <Eye className="h-2.5 w-2.5" /> : <EyeOff className="h-2.5 w-2.5" />}
                            {vis === "public" ? "Public" : "Private"}
                          </span>
                        </div>
                        <div className="text-xs text-slate-600 tabular-nums">
                          ₹{Number(item.unit_price).toLocaleString()} / unit · {item.quantity} avail ·{" "}
                          <span className="capitalize">{item.condition}</span>
                          {item.model_number ? ` · ${item.model_number}` : ""}
                        </div>
                        {item.address && (
                          <div className="text-[11px] text-slate-500 truncate">
                            Pickup: {item.address} {item.contact_phone ? `· ${item.contact_phone}` : ""}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 shrink-0 text-xs">
                        {item.status !== "sold" && (
                          <button
                            type="button"
                            onClick={() =>
                              patchMyListing(item.id, { status: item.status === "paused" ? "active" : "paused" })
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                          >
                            {item.status === "paused" ? (
                              <>
                                <PlayCircle className="h-3.5 w-3.5 text-emerald-600" /> Activate
                              </>
                            ) : (
                              <>
                                <PauseCircle className="h-3.5 w-3.5 text-amber-600" /> Pause
                              </>
                            )}
                          </button>
                        )}
                        {item.status !== "sold" && (
                          <button
                            type="button"
                            onClick={() => patchMyListing(item.id, { status: "sold" })}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5 text-blue-600" /> Mark Sold
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            patchMyListing(item.id, { visibility: vis === "public" ? "private" : "public" })
                          }
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-100"
                        >
                          {vis === "public" ? (
                            <>
                              <EyeOff className="h-3.5 w-3.5" /> Make Private
                            </>
                          ) : (
                            <>
                              <Eye className="h-3.5 w-3.5 text-blue-600" /> Make Public
                            </>
                          )}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Inquiries Section */}
          {activeTab === "my_listings" && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
              <h3 className="font-bold text-slate-900 text-sm">Incoming Buyer Inquiries ({received.length})</h3>
              {received.length === 0 ? (
                <p className="text-xs text-slate-500 py-4 text-center">
                  No incoming buyer inquiries yet. When a company requests one of your listings, you can accept or reject here.
                </p>
              ) : (
                received.map((inq) => (
                  <div
                    key={inq.id}
                    className="rounded-xl border border-amber-200 bg-amber-50/40 p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="space-y-0.5">
                      <div className="font-semibold text-slate-900">
                        {inq.buyer_company} wants {inq.quantity}x {inq.listing?.part_name || "Part"} ({inq.fulfilment_type})
                      </div>
                      <div className="text-slate-600">
                        Phone: {inq.buyer_phone || "N/A"}
                        {inq.delivery_address ? ` · Ship to: ${inq.delivery_address}` : ""}
                      </div>
                      {inq.message && <div className="text-slate-500 italic">&ldquo;{inq.message}&rdquo;</div>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="rounded-lg bg-white px-2.5 py-1 font-medium border capitalize">
                        {inq.status === "rejected" ? "Declined" : inq.status}
                      </span>
                      {inq.status === "pending" && (
                        <>
                          <button
                            type="button"
                            onClick={() => updateInqStatus(inq.id, "accepted")}
                            className="rounded-lg bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-700"
                          >
                            Accept
                          </button>
                          <button
                            type="button"
                            onClick={() => updateInqStatus(inq.id, "declined")}
                            className="rounded-lg bg-red-600 px-2.5 py-1 font-semibold text-white hover:bg-red-700"
                          >
                            Decline
                          </button>
                        </>
                      )}
                      {inq.status === "accepted" && (
                        <button
                          type="button"
                          onClick={() => updateInqStatus(inq.id, "completed")}
                          className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 font-semibold text-white hover:bg-blue-700"
                        >
                          <CheckCircle2 className="h-3 w-3" /> Complete
                        </button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {activeTab === "marketplace" && sent.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
              <h3 className="font-bold text-slate-900 text-sm">My Purchase Requests ({sent.length})</h3>
              <div className="space-y-2.5">
                {sent.map((inq) => {
                  const canContact = inq.status === "accepted" || inq.status === "completed";
                  const statusLbl = inq.status === "rejected" ? "declined" : inq.status;
                  return (
                    <div
                      key={inq.id}
                      className="rounded-xl border border-slate-200 p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs"
                    >
                      <div className="space-y-0.5 min-w-0">
                        <div className="font-semibold text-slate-900">
                          {inq.listing?.part_name || "Surplus Part"} · {inq.quantity} unit(s) ({inq.fulfilment_type})
                        </div>
                        <div className="text-slate-500">
                          Seller: {inq.listing?.company_name || "Company"}
                          {inq.listing?.unit_price != null ? ` · ₹${Number(inq.listing.unit_price).toLocaleString()}/unit` : ""}
                        </div>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                            canContact
                              ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                              : statusLbl === "declined"
                                ? "bg-red-50 text-red-700 border border-red-200"
                                : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {statusLbl}
                        </span>
                        {canContact ? (
                          <button
                            type="button"
                            onClick={() => handleContactSeller(inq)}
                            disabled={contactLoadingId === inq.id}
                            className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                          >
                            <Phone className="h-3.5 w-3.5" />
                            {contactLoadingId === inq.id ? "Loading..." : "Contact seller"}
                          </button>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                            <Lock className="h-3 w-3" /> Contact locked
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Request to Buy Modal */}
      {activeListing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="font-bold text-slate-900">Request to Buy: {activeListing.part_name}</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Submit a formal purchase request to {activeListing.company_name}. Use Contact Details first if you wish to negotiate price, quantity, or condition.
                </p>
              </div>
              <button type="button" onClick={() => setActiveListing(null)}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>
            <form onSubmit={submitInquiry} className="space-y-3 text-sm">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-xs text-slate-600 mb-1">Quantity (max {activeListing.quantity})</label>
                  <input
                    type="number"
                    min={1}
                    max={activeListing.quantity}
                    value={inqQty}
                    onChange={(e) => setInqQty(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-600 mb-1">Fulfillment</label>
                  <select
                    value={fulfilment}
                    onChange={(e) => setFulfilment(e.target.value as any)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 bg-white"
                  >
                    <option value="courier">Delivery</option>
                    <option value="pickup">Pickup</option>
                  </select>
                </div>
              </div>
              {fulfilment === "courier" && (
                <div>
                  <label className="block text-xs text-slate-600 mb-1">Delivery Address</label>
                  <input
                    required
                    value={deliveryAddr}
                    onChange={(e) => setDeliveryAddr(e.target.value)}
                    placeholder="Plot 5, MIDC Bhosari, Pune"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2"
                  />
                </div>
              )}
              <div>
                <label className="block text-xs text-slate-600 mb-1">Message / Offer Terms</label>
                <textarea
                  rows={2}
                  value={inqMessage}
                  onChange={(e) => setInqMessage(e.target.value)}
                  placeholder="Confirm availability, negotiated price, and pickup/delivery timing."
                  className="w-full rounded-xl border border-slate-200 px-3 py-2"
                />
              </div>
              <div className="flex gap-2 justify-end">
                <button type="button" onClick={() => setActiveListing(null)} className="rounded-xl border px-4 py-2 text-xs">
                  Cancel
                </button>
                <button type="submit" className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white">
                  Submit Request to Buy
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Authorized Seller Contact Details Modal */}
      {sellerContactModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-5 shadow-2xl space-y-4 border border-slate-200">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wider text-emerald-700">
                  {sellerContactModal.is_inquiry_unlocked ? "Request Accepted — Seller Contact" : "Authorized Business Contact"}
                </div>
                <h3 className="font-bold text-slate-900 text-base">
                  {sellerContactModal.company_name || "Seller Contact"}
                </h3>
                {sellerContactModal.part_name && (
                  <p className="text-xs text-slate-500">{sellerContactModal.part_name}</p>
                )}
              </div>
              <button type="button" onClick={() => setSellerContactModal(null)}>
                <X className="h-4 w-4 text-slate-400" />
              </button>
            </div>

            {sellerContactModal.authorized === false ? (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
                {sellerContactModal.message || "Direct contact is disabled by this seller. Please use Request to Buy."}
              </div>
            ) : (
              <>
                <div className="rounded-xl bg-slate-50 border border-slate-200 p-3.5 space-y-2 text-xs">
                  <div>
                    <span className="font-semibold text-slate-600">Business Phone:</span>{" "}
                    <span className="font-mono font-semibold text-slate-900">
                      {sellerContactModal.phone || "Not provided by seller"}
                    </span>
                  </div>
                  {sellerContactModal.contact_email && (
                    <div>
                      <span className="font-semibold text-slate-600">Business Email:</span>{" "}
                      <span className="text-slate-800">{sellerContactModal.contact_email}</span>
                    </div>
                  )}
                  {(sellerContactModal.address || sellerContactModal.business_location) && (
                    <div>
                      <span className="font-semibold text-slate-600">Location:</span>{" "}
                      <span className="text-slate-800">
                        {sellerContactModal.address || sellerContactModal.business_location}
                      </span>
                    </div>
                  )}
                </div>
                {!sellerContactModal.is_inquiry_unlocked && (
                  <p className="text-[11px] text-slate-500">
                    Contacting the seller lets you negotiate price, quantity, and product condition directly — it does not submit a purchase request or payment.
                  </p>
                )}
              </>
            )}

            <div className="flex flex-wrap items-center justify-end gap-2 text-xs">
              {sellerContactModal.authorized !== false && sellerContactModal.phone && (
                <>
                  <button
                    type="button"
                    onClick={() => openDialer(sellerContactModal.phone!)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 font-semibold text-slate-800 hover:bg-slate-50"
                  >
                    <Phone className="h-3.5 w-3.5 text-blue-600" /> Call Seller
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (sellerContactModal.whatsapp_link) {
                        window.open(sellerContactModal.whatsapp_link, "_blank", "noopener,noreferrer");
                      } else {
                        openWhatsapp(
                          sellerContactModal.phone!,
                          sellerContactModal.company_name,
                          sellerContactModal.part_name
                        );
                      }
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 font-semibold text-white hover:bg-emerald-700"
                  >
                    <MessageCircle className="h-3.5 w-3.5" /> WhatsApp to Negotiate
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => setSellerContactModal(null)}
                className="rounded-xl border border-slate-200 px-3 py-2 font-medium text-slate-600 hover:bg-slate-50"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
