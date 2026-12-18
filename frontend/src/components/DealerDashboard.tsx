import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  Download,
  Edit3,
  FileSpreadsheet,
  Gift,
  IndianRupee,
  MessageCircle,
  Package,
  Phone,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Store,
  Trash2,
  Truck,
  Upload,
  UserPlus,
  Users,
} from "lucide-react";
import { API_BASE, apiFetch, getAuthHeaders } from "../api";
import { LIVE_POLL_INTERVAL_MS, useLiveFeedPolling } from "../hooks/useLiveFeedPolling";
import {
  DealerAlert,
  DealerCustomer,
  DealerPackage,
  Location,
  OrderRecord,
} from "../types";
import { VerifiedBadge, buildWhatsappLink } from "./PickupQrCode";

interface Props {
  userLocation: Location;
  activeSection: "customers" | "stock" | "profile";
  onNavigateSection?: (section: "customers" | "stock" | "profile") => void;
  externalNav?: { supplierId?: string | null; subTab?: "directory" | "quotes" | "orders"; nonce?: number } | null;
  onNotificationsChanged?: () => void;
}

export const DealerDashboard: React.FC<Props> = ({
  userLocation,
  activeSection,
  onNavigateSection,
  externalNav,
  onNotificationsChanged,
}) => {
  const [shops, setShops] = useState<any[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [customerSubTab, setCustomerSubTab] = useState<"directory" | "quotes" | "orders">("directory");
  const [notice, setNotice] = useState<string | null>(null);

  // Data per shop
  const [customers, setCustomers] = useState<DealerCustomer[]>([]);
  const [packages, setPackages] = useState<DealerPackage[]>([]);
  const [alerts, setAlerts] = useState<DealerAlert[]>([]);
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [inventory, setInventory] = useState<any[]>([]);
  const [salesMetrics, setSalesMetrics] = useState<any>(null);
  const [loadingDetails, setLoadingDetails] = useState(false);
  const [stockSearch, setStockSearch] = useState("");

  // Register new shop
  const [showNewShop, setShowNewShop] = useState(false);
  const [newName, setNewName] = useState("");
  const [newType, setNewType] = useState("dealer");
  const [newPhone, setNewPhone] = useState("+91 ");
  const [newAddress, setNewAddress] = useState("Bhosari MIDC, Pune");

  // Add customer & package forms
  const [custName, setCustName] = useState("");
  const [custPhone, setCustPhone] = useState("+91 ");
  const [custVehicle, setCustVehicle] = useState("");
  const [custNotes, setCustNotes] = useState("");
  const [assignTargetCustomer, setAssignTargetCustomer] = useState<DealerCustomer | null>(null);
  const [assignPkgId, setAssignPkgId] = useState("");

  const [pkgName, setPkgName] = useState("");
  const [pkgType, setPkgType] = useState<"service" | "bulk_discount" | "fleet_tier">("service");
  const [pkgPrice, setPkgPrice] = useState(1999);
  const [pkgDiscount, setPkgDiscount] = useState(10);
  const [pkgCredits, setPkgCredits] = useState(4);
  const [pkgDays, setPkgDays] = useState(365);
  const [pkgDesc, setPkgDesc] = useState("");

  // Stock CSV & manual add
  const [csvMode, setCsvMode] = useState<"add" | "replace" | "remove">("add");
  const [partName, setPartName] = useState("");
  const [modelNo, setModelNo] = useState("");
  const [brand, setBrand] = useState("");
  const [category, setCategory] = useState("auto_parts");
  const [itemCondition, setItemCondition] = useState<"new" | "used" | "surplus" | "refurbished">("new");
  const [qty, setQty] = useState(10);
  const [price, setPrice] = useState(450);
  const [itemDesc, setItemDesc] = useState("");
  const [itemImgUrl, setItemImgUrl] = useState("");
  const [editingItem, setEditingItem] = useState<any | null>(null);

  // Alert quote reply modal
  const [replyAlert, setReplyAlert] = useState<DealerAlert | null>(null);
  const [qAvail, setQAvail] = useState<"in_stock" | "partial" | "out_of_stock">("in_stock");
  const [qPrice, setQPrice] = useState<string>("450");
  const [qShipping, setQShipping] = useState<string>("120");
  const [qDays, setQDays] = useState<string>("1");
  const [qDeliveryText, setQDeliveryText] = useState<string>("");
  const [qStockQty, setQStockQty] = useState<string>("10");
  const [qCondition, setQCondition] = useState<string>("oem");
  const [qPickupWin, setQPickupWin] = useState("Today, 10:00 AM – 7:00 PM");
  const [qTtlHours, setQTtlHours] = useState(24);
  const [qBrand, setQBrand] = useState("");
  const [qWarranty, setQWarranty] = useState(12);
  const [qNotes, setQNotes] = useState("In stock and ready for pickup or local delivery.");
  const [qItemDrafts, setQItemDrafts] = useState<
    Array<{
      item_id: string;
      part_name: string;
      model_number?: string | null;
      product_details?: string | null;
      quantity: number;
      status: "available" | "partial" | "not_available";
      unit_price: string;
      stock_quantity: string;
      condition: string;
      brand: string;
      delivery_days: string;
      delivery_text: string;
      warranty_months: string;
      notes: string;
    }>
  >([]);

  // Shop profile + KYC + policies
  const [pName, setPName] = useState("");
  const [pPhone, setPPhone] = useState("");
  const [pExtraPhones, setPExtraPhones] = useState("");
  const [pAddress, setPAddress] = useState("");
  const [pEmail, setPEmail] = useState("");
  const [pDesc, setPDesc] = useState("");
  const [pOptIn, setPOptIn] = useState(true);
  const [offersDelivery, setOffersDelivery] = useState(true);
  const [defaultDeliveryFee, setDefaultDeliveryFee] = useState(120);
  const [pickupWindowText, setPickupWindowText] = useState("Mon–Sat, 9:30 AM – 7:00 PM");
  const [acceptsCashPickup, setAcceptsCashPickup] = useState(true);
  const [partialPct, setPartialPct] = useState(20);
  const [cancelPolicy, setCancelPolicy] = useState<"free_before_dispatch" | "no_cancel_after_ready" | "fee_10_pct">("free_before_dispatch");
  const [cancelFeePct, setCancelFeePct] = useState(0);

  // KYC
  const [gstin, setGstin] = useState("");
  const [licenseNo, setLicenseNo] = useState("");
  const [preferredBadge, setPreferredBadge] = useState<"Verified Shop" | "Trusted Seller">("Verified Shop");

  // Carrier input for out-for-delivery
  const [carrier, setCarrier] = useState("Local Courier");
  const [trackNo, setTrackNo] = useState("");

  const activeShop = shops.find((s) => s.id === activeId) || null;
  const hydratedShopIdRef = React.useRef<string>("");

  const hydrateProfileForm = (cur: any) => {
    if (!cur) return;
    setPName(cur.name || "");
    setPPhone(cur.phone || "");
    setPExtraPhones((cur.extra_phones || []).join(", "));
    setPAddress(cur.address || "");
    setPEmail(cur.email || "");
    setPDesc(cur.description || "");
    setPOptIn(Boolean(cur.whatsapp_opt_in));
    setOffersDelivery(cur.offers_delivery !== false);
    setDefaultDeliveryFee(Number(cur.default_delivery_fee ?? 120));
    setPickupWindowText(cur.pickup_window_text || "Mon–Sat, 9:30 AM – 7:00 PM");
    setAcceptsCashPickup(cur.accepts_cash_on_pickup !== false);
    setPartialPct(Number(cur.partial_payment_pct ?? 20));
    setCancelPolicy((cur.cancellation_policy as any) || "free_before_dispatch");
    setCancelFeePct(Number(cur.cancellation_fee_pct ?? 0));
    setGstin(cur.gstin || "");
    setLicenseNo(cur.shop_license_no || "");
    hydratedShopIdRef.current = cur.id || "";
  };

  const loadShops = async (forceHydrateId?: string) => {
    try {
      const res = await apiFetch<{ suppliers: any[] }>("/api/v1/dealer/me");
      const list = res.suppliers || [];
      setShops(list);
      const targetId = forceHydrateId || activeId || list[0]?.id || "";
      if (list.length > 0 && !activeId) {
        setActiveId(list[0].id);
      }
      if (forceHydrateId) {
        const updated = list.find((x) => x.id === forceHydrateId);
        if (updated) hydrateProfileForm(updated);
      } else if (targetId && hydratedShopIdRef.current !== targetId) {
        const initial = list.find((x) => x.id === targetId);
        if (initial) hydrateProfileForm(initial);
      }
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  /** Background-safe live-feed loader: only refreshes incoming quote alerts, orders, and sales metrics. */
  const loadShopLiveFeeds = React.useCallback(async (sid: string) => {
    if (!sid) return;
    try {
      const [aRes, oRes, sRes] = await Promise.all([
        apiFetch<{ alerts: DealerAlert[] }>(`/api/v1/dealer/alerts?supplier_id=${sid}`),
        apiFetch<{ orders: OrderRecord[] }>(`/api/v1/dealer/suppliers/${sid}/orders`),
        apiFetch<{ metrics: any }>(`/api/v1/dealer/suppliers/${sid}/sales`).catch(() => ({ metrics: null })),
      ]);
      setAlerts(aRes.alerts || []);
      setOrders(oRes.orders || []);
      setSalesMetrics(sRes.metrics || null);
    } catch {
      // keep existing live feed state if background poll fails transiently
    }
  }, []);

  const loadInventoryOnly = async (sid: string) => {
    if (!sid) return;
    const iRes = await apiFetch<{ items: any[] }>(`/api/v1/dealer/suppliers/${sid}/inventory`);
    setInventory(iRes.items || []);
  };

  const loadCustomersAndPackages = async (sid: string) => {
    if (!sid) return;
    const [cRes, pRes] = await Promise.all([
      apiFetch<{ customers: DealerCustomer[] }>(`/api/v1/dealer/suppliers/${sid}/customers`),
      apiFetch<{ packages: DealerPackage[] }>(`/api/v1/dealer/suppliers/${sid}/packages`),
    ]);
    setCustomers(cRes.customers || []);
    setPackages(pRes.packages || []);
  };

  const loadShopDetails = async (sid: string, opts?: { hydrateProfile?: boolean }) => {
    if (!sid) return;
    setLoadingDetails(true);
    try {
      const [cRes, pRes, aRes, oRes, iRes, sRes] = await Promise.all([
        apiFetch<{ customers: DealerCustomer[] }>(`/api/v1/dealer/suppliers/${sid}/customers`),
        apiFetch<{ packages: DealerPackage[] }>(`/api/v1/dealer/suppliers/${sid}/packages`),
        apiFetch<{ alerts: DealerAlert[] }>(`/api/v1/dealer/alerts?supplier_id=${sid}`),
        apiFetch<{ orders: OrderRecord[] }>(`/api/v1/dealer/suppliers/${sid}/orders`),
        apiFetch<{ items: any[] }>(`/api/v1/dealer/suppliers/${sid}/inventory`),
        apiFetch<{ metrics: any }>(`/api/v1/dealer/suppliers/${sid}/sales`).catch(() => ({ metrics: null })),
      ]);
      setCustomers(cRes.customers || []);
      setPackages(pRes.packages || []);
      setAlerts(aRes.alerts || []);
      setOrders(oRes.orders || []);
      setInventory(iRes.items || []);
      setSalesMetrics(sRes.metrics || null);

      if (opts?.hydrateProfile || hydratedShopIdRef.current !== sid) {
        const cur = shops.find((x) => x.id === sid);
        if (cur) hydrateProfileForm(cur);
      }
    } catch (e: any) {
      setNotice(e.message);
    } finally {
      setLoadingDetails(false);
    }
  };

  useEffect(() => {
    loadShops();
  }, []);

  useEffect(() => {
    if (activeId) {
      loadShopDetails(activeId, { hydrateProfile: hydratedShopIdRef.current !== activeId });
    }
  }, [activeId]);

  useEffect(() => {
    if (!activeId || hydratedShopIdRef.current === activeId) return;
    const cur = shops.find((x) => x.id === activeId);
    if (cur) hydrateProfileForm(cur);
  }, [activeId, shops]);

  useEffect(() => {
    if (!externalNav) return;
    if (externalNav.supplierId && shops.some((s) => s.id === externalNav.supplierId)) {
      setActiveId(externalNav.supplierId);
    }
    if (externalNav.subTab) {
      setCustomerSubTab(externalNav.subTab);
    }
    if (externalNav.supplierId || activeId) {
      loadShopLiveFeeds(externalNav.supplierId || activeId);
    }
  }, [externalNav?.nonce]);

  const pollLiveFeeds = React.useCallback(() => {
    if (activeId) return loadShopLiveFeeds(activeId);
  }, [activeId, loadShopLiveFeeds]);

  useLiveFeedPolling(pollLiveFeeds, Boolean(activeId), LIVE_POLL_INTERVAL_MS);

  const registerShop = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await apiFetch<{ supplier: any }>("/api/v1/suppliers", {
        method: "POST",
        body: JSON.stringify({
          name: newName,
          supplier_type: newType,
          phone: newPhone,
          address: newAddress,
          lat: userLocation.lat,
          lng: userLocation.lng,
        }),
      });
      setShowNewShop(false);
      setNewName("");
      await loadShops();
      setActiveId(res.supplier.id);
      setNotice(`Registered "${res.supplier.name}".`);
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  // ---- Customer & Package Handlers ----
  const addCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeId) return;
    try {
      await apiFetch(`/api/v1/dealer/suppliers/${activeId}/customers`, {
        method: "POST",
        body: JSON.stringify({
          name: custName,
          phone: custPhone,
          vehicle_or_machine: custVehicle || undefined,
          notes: custNotes || undefined,
        }),
      });
      setCustName("");
      setCustPhone("+91 ");
      setCustVehicle("");
      setCustNotes("");
      setNotice("Customer saved.");
      await loadCustomersAndPackages(activeId);
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  const deleteCustomer = async (customerId: string) => {
    await apiFetch(`/api/v1/dealer/customers/${customerId}`, { method: "DELETE" });
    await loadCustomersAndPackages(activeId);
  };

  const createPackage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeId) return;
    try {
      await apiFetch(`/api/v1/dealer/suppliers/${activeId}/packages`, {
        method: "POST",
        body: JSON.stringify({
          name: pkgName,
          package_type: pkgType,
          price: Number(pkgPrice),
          discount_pct: Number(pkgDiscount),
          credits_total: Number(pkgCredits),
          validity_days: Number(pkgDays),
          description: pkgDesc || undefined,
        }),
      });
      setPkgName("");
      setPkgDesc("");
      setNotice("Customer package created.");
      await loadCustomersAndPackages(activeId);
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  const deletePackage = async (pkgId: string) => {
    await apiFetch(`/api/v1/dealer/packages/${pkgId}`, { method: "DELETE" });
    await loadCustomersAndPackages(activeId);
  };

  const assignPackage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignTargetCustomer || !assignPkgId) return;
    await apiFetch(`/api/v1/dealer/customers/${assignTargetCustomer.id}/packages`, {
      method: "POST",
      body: JSON.stringify({ package_id: assignPkgId }),
    });
    setAssignTargetCustomer(null);
    setAssignPkgId("");
    setNotice("Package assigned to customer.");
    await loadCustomersAndPackages(activeId);
  };

  const redeemCredit = async (assignmentId: string) => {
    try {
      await apiFetch(`/api/v1/dealer/customer-packages/${assignmentId}/redeem`, { method: "POST" });
      await loadCustomersAndPackages(activeId);
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  // ---- Quotes & Orders ----
  const openReplyModal = (a: DealerAlert) => {
    setReplyAlert(a);
    const derivedAvail =
      a.quote?.availability === "out_of_stock" || a.response_status === "not_available"
        ? "out_of_stock"
        : a.quote?.availability === "partial" || a.response_status === "partial"
          ? "partial"
          : "in_stock";
    setQAvail(derivedAvail);
    setQPrice(a.quote?.unit_price != null ? String(a.quote.unit_price) : "450");
    setQShipping(a.quote?.shipping_cost != null ? String(a.quote.shipping_cost) : "120");
    setQDays(a.quote?.delivery_days != null ? String(a.quote.delivery_days) : "1");
    setQDeliveryText(a.quote?.delivery_text || "");
    setQStockQty(a.quote?.stock_quantity != null ? String(a.quote.stock_quantity) : String(a.quantity || 10));
    setQCondition(a.quote?.condition || "oem");
    setQPickupWin(a.quote?.pickup_window || activeShop?.pickup_window_text || "Today, 10:00 AM – 7:00 PM");
    setQBrand(a.quote?.brand || "");
    setQWarranty(a.quote?.warranty_months != null ? Number(a.quote.warranty_months) : 12);
    setQNotes(a.quote?.notes || "In stock and ready for pickup or local delivery.");
    const items = a.items && a.items.length > 0 ? a.items : [];
    setQItemDrafts(
      items.map((it) => ({
        item_id: it.item_id,
        part_name: it.part_name,
        model_number: it.model_number,
        product_details: it.product_details,
        quantity: it.quantity || 1,
        status:
          it.status === "not_available"
            ? "not_available"
            : it.status === "partial"
              ? "partial"
              : "available",
        unit_price: it.quote?.unit_price != null ? String(it.quote.unit_price) : "",
        stock_quantity:
          it.quote?.stock_quantity != null ? String(it.quote.stock_quantity) : String(it.quantity || 1),
        condition: it.quote?.condition || "oem",
        brand: it.quote?.brand || "",
        delivery_days: it.quote?.delivery_days != null ? String(it.quote.delivery_days) : "1",
        delivery_text: it.quote?.delivery_text || "",
        warranty_months: it.quote?.warranty_months != null ? String(it.quote.warranty_months) : "6",
        notes: it.quote?.notes || "",
      }))
    );
  };

  const submitAlertReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!replyAlert) return;
    try {
      const isOos = qAvail === "out_of_stock";
      const isMulti = Boolean(replyAlert.is_multi_item || (replyAlert.items && replyAlert.items.length > 1));

      if (isOos) {
        await apiFetch(`/api/v1/dealer/alerts/${replyAlert.id}/respond`, {
          method: "POST",
          body: JSON.stringify({
            availability: "out_of_stock",
            response_status: "not_available",
            status: "closed",
          }),
        });
        setReplyAlert(null);
        setNotice("Quote request marked Not Available and closed.");
        await loadShopLiveFeeds(activeId);
        onNotificationsChanged?.();
        return;
      }

      const payload: any = {
        availability: qAvail,
        response_status: qAvail === "partial" ? "partial" : "available",
        shipping_cost: qShipping !== "" ? Number(qShipping) : undefined,
        pickup_window: qPickupWin || undefined,
        ttl_hours: Number(qTtlHours),
        notes: qNotes || undefined,
        status: "quoted",
      };

      if (isMulti && qItemDrafts.length > 0) {
        payload.item_quotes = qItemDrafts.map((d) => ({
          item_id: d.item_id,
          part_name: d.part_name,
          status: d.status,
          unit_price: d.status !== "not_available" && d.unit_price !== "" ? Number(d.unit_price) : undefined,
          stock_quantity: d.status !== "not_available" && d.stock_quantity !== "" ? Number(d.stock_quantity) : undefined,
          condition: d.status !== "not_available" ? d.condition || undefined : undefined,
          brand: d.status !== "not_available" ? d.brand.trim() || undefined : undefined,
          delivery_days: d.status !== "not_available" && d.delivery_days !== "" ? Number(d.delivery_days) : undefined,
          delivery_text: d.status !== "not_available" ? d.delivery_text.trim() || undefined : undefined,
          warranty_months: d.status !== "not_available" && d.warranty_months !== "" ? Number(d.warranty_months) : undefined,
          notes: d.notes.trim() || undefined,
        }));
        payload.condition = qCondition;
        payload.brand = qBrand || undefined;
      } else {
        payload.stock_quantity = qStockQty !== "" ? Number(qStockQty) : undefined;
        payload.unit_price = qPrice !== "" ? Number(qPrice) : undefined;
        payload.delivery_days = qDays !== "" ? Number(qDays) : undefined;
        payload.delivery_text = qDeliveryText.trim() || undefined;
        payload.condition = qCondition;
        payload.brand = qBrand.trim() || undefined;
        payload.warranty_months = Number(qWarranty);
      }

      await apiFetch(`/api/v1/dealer/alerts/${replyAlert.id}/respond`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setReplyAlert(null);
      setNotice("Quotation saved and sent to customer (with WhatsApp & in-app notification).");
      await loadShopLiveFeeds(activeId);
      onNotificationsChanged?.();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const updateOrderStage = async (
    orderId: string,
    stage: "accepted" | "processing" | "ready_for_pickup" | "out_for_delivery" | "completed"
  ) => {
    try {
      await apiFetch(`/api/v1/dealer/orders/${orderId}/status`, {
        method: "POST",
        body: JSON.stringify({
          stage,
          carrier: stage === "out_for_delivery" ? carrier : undefined,
          tracking_number: stage === "out_for_delivery" ? trackNo || `PF-${orderId.slice(0, 6).toUpperCase()}` : undefined,
          mark_balance_paid: stage === "completed",
        }),
      });
      setNotice(`Order updated to ${stage.replace(/_/g, " ")}.`);
      await loadShopLiveFeeds(activeId);
      onNotificationsChanged?.();
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  const verifyCashCollected = async (orderId: string) => {
    try {
      await apiFetch(`/api/v1/dealer/orders/${orderId}/verify-cash`, { method: "POST" });
      setNotice("Cash / balance payment marked settled.");
      await loadShopLiveFeeds(activeId);
      onNotificationsChanged?.();
    } catch (e: any) {
      setNotice(e.message);
    }
  };

  // ---- Stock Management (CSV Add/Replace/Remove + Manual CRUD) ----
  const addInventory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeId) return;
    await apiFetch(`/api/v1/dealer/suppliers/${activeId}/inventory`, {
      method: "POST",
      body: JSON.stringify({
        part_name: partName,
        model_number: modelNo || undefined,
        manufacturer: brand || undefined,
        category: category || undefined,
        condition: itemCondition,
        quantity: Number(qty),
        unit_price: Number(price),
        description: itemDesc.trim() || undefined,
        image_url: itemImgUrl.trim() || undefined,
      }),
    });
    setPartName("");
    setModelNo("");
    setBrand("");
    setItemDesc("");
    setItemImgUrl("");
    setNotice("Item added to stock database.");
    await loadInventoryOnly(activeId);
  };

  const saveEditInventory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingItem) return;
    try {
      await apiFetch(`/api/v1/dealer/inventory/${editingItem.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          part_name: editingItem.part_name,
          model_number: editingItem.model_number || undefined,
          manufacturer: editingItem.manufacturer || undefined,
          category: editingItem.category || undefined,
          condition: editingItem.condition || "new",
          quantity: editingItem.quantity !== "" && editingItem.quantity != null ? Number(editingItem.quantity) : undefined,
          unit_price: editingItem.unit_price !== "" && editingItem.unit_price != null ? Number(editingItem.unit_price) : undefined,
          description: editingItem.description || undefined,
          image_url: editingItem.image_url || undefined,
        }),
      });
      setEditingItem(null);
      setNotice("Product updated.");
      await loadInventoryOnly(activeId);
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const deleteInventory = async (itemId: string) => {
    await apiFetch(`/api/v1/dealer/inventory/${itemId}`, { method: "DELETE" });
    await loadInventoryOnly(activeId);
  };

  const uploadCsvStock = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !activeId) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await apiFetch<any>(`/api/v1/dealer/suppliers/${activeId}/inventory/import-csv?mode=${csvMode}`, {
        method: "POST",
        body: fd,
      });
      if (csvMode === "remove") {
        setNotice(`Removed ${res.removed || 0} matching item(s) using ${file.name}.`);
      } else {
        setNotice(`${csvMode === "replace" ? "Replaced stock with" : "Added"} ${res.imported || 0} item(s) from ${file.name}.`);
      }
      await loadInventoryOnly(activeId);
    } catch (err: any) {
      setNotice(err.message);
    }
    e.target.value = "";
  };

  const downloadSampleCsv = () => {
    const sample =
      "part_name,model_number,manufacturer,category,quantity,unit_price,condition\n" +
      "Car Front Brake Pad Set,BP-0986AB1,Bosch,auto_parts,20,1450,new\n" +
      "Car Oil Filter Spin-On,OF-9100,Mahle,auto_parts,35,320,new\n";
    const blob = new Blob([sample], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "stock_template.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const downloadExportCsv = async () => {
    if (!activeId) return;
    const resp = await fetch(`${API_BASE}/api/v1/dealer/suppliers/${activeId}/inventory/export-csv`, {
      headers: getAuthHeaders(),
    });
    const text = await resp.text();
    const blob = new Blob([text], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `inventory_${activeId.slice(0, 8)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // ---- Profile & KYC ----
  const saveShopProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeId) return;
    const extra = pExtraPhones
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    await apiFetch(`/api/v1/dealer/suppliers/${activeId}`, {
      method: "PATCH",
      body: JSON.stringify({
        name: pName || undefined,
        phone: pPhone || undefined,
        extra_phones: extra,
        address: pAddress || undefined,
        email: pEmail || undefined,
        description: pDesc || undefined,
        whatsapp_opt_in: pOptIn,
        offers_delivery: offersDelivery,
        default_delivery_fee: Number(defaultDeliveryFee),
        pickup_window_text: pickupWindowText,
        accepts_cash_on_pickup: acceptsCashPickup,
        partial_payment_pct: Number(partialPct),
        cancellation_policy: cancelPolicy,
        cancellation_fee_pct: cancelPolicy === "fee_10_pct" ? 10 : Number(cancelFeePct),
      }),
    });
    setNotice("Dealership profile & policies saved.");
    await loadShops(activeId);
  };

  const submitKyc = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeId) return;
    try {
      const res = await apiFetch<any>(`/api/v1/dealer/suppliers/${activeId}/kyc`, {
        method: "POST",
        body: JSON.stringify({
          gstin,
          shop_license_no: licenseNo,
          phone_verified: true,
          email_verified: true,
          preferred_badge: preferredBadge,
        }),
      });
      setNotice(
        res.kyc_status === "verified"
          ? `KYC approved! Your shop now displays the "${preferredBadge}" badge.`
          : "KYC submitted for verification."
      );
      await loadShops(activeId);
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const filteredInventory = inventory.filter((it) => {
    if (!stockSearch.trim()) return true;
    const q = stockSearch.toLowerCase();
    return `${it.part_name} ${it.model_number || ""} ${it.manufacturer || ""} ${it.category || ""}`
      .toLowerCase()
      .includes(q);
  });

  const newQuoteRequestsCount = salesMetrics?.new_alerts ?? alerts.filter((a) => a.status === "new").length;
  const openOrdersCount = orders.filter((o) => !["delivered", "completed", "cancelled"].includes(o.status)).length;
  const lowStockCount =
    salesMetrics?.low_stock_count ?? inventory.filter((i) => i.quantity != null && i.quantity <= 5).length;
  const totalRevenue =
    salesMetrics?.total_revenue ??
    orders
      .filter((o) => o.status !== "cancelled")
      .reduce((acc, o) => acc + Number(o.paid_amount || (["paid", "shipped", "delivered", "completed"].includes(o.status) ? o.total_amount : 0)), 0);

  return (
    <div className="space-y-5">
      {notice && (
        <div className="rounded-xl border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs text-blue-900 flex items-center justify-between">
          <span>{notice}</span>
          <button onClick={() => setNotice(null)} className="font-semibold underline">
            Dismiss
          </button>
        </div>
      )}

      {/* Shop Switcher Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-slate-900 text-white">
            <Store className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-slate-500">Active Dealership</span>
              {activeShop && (
                <VerifiedBadge
                  verified={Boolean(activeShop.verified || activeShop.kyc_status === "verified")}
                  badge={activeShop.verification_badge}
                  compact
                />
              )}
            </div>
            {shops.length > 0 ? (
              <select
                value={activeId}
                onChange={(e) => setActiveId(e.target.value)}
                className="mt-0.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1 text-sm font-bold text-slate-900"
              >
                {shops.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.supplier_type})
                  </option>
                ))}
              </select>
            ) : (
              <div className="text-sm font-semibold text-slate-800">Register your shop to get started</div>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {activeId && (
            <button
              type="button"
              onClick={() => loadShopDetails(activeId)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingDetails ? "animate-spin" : ""}`} /> Refresh
            </button>
          )}
          <button
            onClick={() => setShowNewShop(!showNewShop)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 transition"
          >
            <Plus className="h-4 w-4" /> Register Shop
          </button>
        </div>
      </div>

      {showNewShop && (
        <form onSubmit={registerShop} className="rounded-2xl border border-emerald-200 bg-emerald-50/40 p-4 grid grid-cols-1 md:grid-cols-5 gap-3 text-sm">
          <input required value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Shop / Dealership Name" className="rounded-xl border bg-white px-3 py-2" />
          <select value={newType} onChange={(e) => setNewType(e.target.value)} className="rounded-xl border bg-white px-3 py-2">
            <option value="dealer">Dealer</option>
            <option value="repair_shop">Repair / Service Shop</option>
            <option value="factory">Factory / Surplus</option>
          </select>
          <input value={newPhone} onChange={(e) => setNewPhone(e.target.value)} placeholder="Phone (+91...)" className="rounded-xl border bg-white px-3 py-2" />
          <input value={newAddress} onChange={(e) => setNewAddress(e.target.value)} placeholder="Address" className="rounded-xl border bg-white px-3 py-2" />
          <button type="submit" className="rounded-xl bg-emerald-600 font-semibold text-white py-2">Create Shop</button>
        </form>
      )}

      {/* KPI Row above existing tabs */}
      {activeId && (
        loadingDetails ? (
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3" aria-label="Loading KPIs">
            {[0, 1, 2, 3].map((k) => (
              <div key={k} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs animate-pulse space-y-2">
                <div className="h-3 w-28 rounded bg-slate-200" />
                <div className="h-7 w-16 rounded bg-slate-200" />
                <div className="h-3 w-20 rounded bg-slate-100" />
              </div>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <button
              type="button"
              onClick={() => {
                onNavigateSection?.("customers");
                setCustomerSubTab("quotes");
              }}
              className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>New Quote Requests</span>
                <Bell className={`h-4 w-4 ${newQuoteRequestsCount > 0 ? "text-blue-600" : "text-slate-400"}`} />
              </div>
              <div className="mt-1.5 text-2xl font-bold text-slate-900 tabular-nums">{newQuoteRequestsCount}</div>
              <div className="text-[11px] text-slate-500">{alerts.length} total inquiries</div>
            </button>

            <button
              type="button"
              onClick={() => {
                onNavigateSection?.("customers");
                setCustomerSubTab("orders");
              }}
              className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Open Orders</span>
                <Package className="h-4 w-4 text-blue-600" />
              </div>
              <div className="mt-1.5 text-2xl font-bold text-slate-900 tabular-nums">{openOrdersCount}</div>
              <div className="text-[11px] text-slate-500">{orders.length} total orders</div>
            </button>

            <button
              type="button"
              onClick={() => onNavigateSection?.("stock")}
              className="text-left rounded-2xl border border-slate-200 bg-white p-4 shadow-xs hover:border-blue-300 transition"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Low-Stock Items</span>
                <AlertTriangle className={`h-4 w-4 ${lowStockCount > 0 ? "text-amber-600" : "text-slate-400"}`} />
              </div>
              <div className="mt-1.5 text-2xl font-bold text-slate-900 tabular-nums">{lowStockCount}</div>
              <div className="text-[11px] text-slate-500">{inventory.length} SKU(s) tracked</div>
            </button>

            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Revenue</span>
                <IndianRupee className="h-4 w-4 text-emerald-600" />
              </div>
              <div className="mt-1.5 text-2xl font-bold text-slate-900 tabular-nums">
                ₹{Number(totalRevenue).toLocaleString()}
              </div>
              <div className="text-[11px] text-slate-500 tabular-nums">
                {salesMetrics?.pending_revenue
                  ? `₹${Number(salesMetrics.pending_revenue).toLocaleString()} pending`
                  : `${orders.filter((o) => ["paid", "shipped", "delivered"].includes(o.status)).length} paid order(s)`}
              </div>
            </div>
          </div>
        )
      )}

      {activeId && activeSection === "customers" && (
        <div className="space-y-5">
          {/* Sub-navigation inside Customer Management */}
          <div className="flex flex-wrap gap-2">
            {[
              { id: "directory", label: `Customers & Packages (${customers.length})`, icon: Users },
              { id: "quotes", label: `Quote Requests (${alerts.filter((a) => a.status === "new").length} new)`, icon: Bell },
              { id: "orders", label: `Customer Orders (${orders.length})`, icon: Package },
            ].map((t) => {
              const Icon = t.icon;
              return (
                <button
                  key={t.id}
                  onClick={() => setCustomerSubTab(t.id as any)}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold border transition ${
                    customerSubTab === t.id
                      ? "bg-slate-900 text-white border-slate-900"
                      : "bg-white text-slate-600 border-slate-200 hover:bg-slate-50"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" /> {t.label}
                </button>
              );
            })}
          </div>

          {customerSubTab === "directory" && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              {/* Add Customer & Create Package Forms */}
              <div className="lg:col-span-4 space-y-5">
                <form onSubmit={addCustomer} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3 text-sm">
                  <div className="flex items-center gap-2 font-bold text-slate-900">
                    <UserPlus className="h-4 w-4 text-blue-600" /> Add Customer Number
                  </div>
                  <input required value={custName} onChange={(e) => setCustName(e.target.value)} placeholder="Customer / Fleet Name *" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <input required value={custPhone} onChange={(e) => setCustPhone(e.target.value)} placeholder="WhatsApp / Phone (+91...)" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <input value={custVehicle} onChange={(e) => setCustVehicle(e.target.value)} placeholder="Vehicle / Machine (e.g. Swift Dzire)" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <input value={custNotes} onChange={(e) => setCustNotes(e.target.value)} placeholder="Notes" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <button type="submit" className="w-full rounded-xl bg-slate-900 py-2.5 text-xs font-semibold text-white hover:bg-slate-800">
                    Save Customer
                  </button>
                </form>

                <form onSubmit={createPackage} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3 text-sm">
                  <div className="flex items-center gap-2 font-bold text-slate-900">
                    <Gift className="h-4 w-4 text-emerald-600" /> Create Service / Bulk Package
                  </div>
                  <input required value={pkgName} onChange={(e) => setPkgName(e.target.value)} placeholder="Package Name (e.g. Oil & Filter Pack)" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <select value={pkgType} onChange={(e) => setPkgType(e.target.value as any)} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2">
                    <option value="service">Service / Maintenance Pack</option>
                    <option value="bulk_discount">Bulk Discount Package</option>
                    <option value="fleet_tier">Fleet Tier</option>
                  </select>
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div>
                      <label className="text-slate-500">Price (₹)</label>
                      <input type="number" min={0} value={pkgPrice} onChange={(e) => setPkgPrice(Number(e.target.value))} className="w-full rounded-xl border border-slate-200 px-3 py-2 mt-1" />
                    </div>
                    <div>
                      <label className="text-slate-500">Discount %</label>
                      <input type="number" min={0} max={90} value={pkgDiscount} onChange={(e) => setPkgDiscount(Number(e.target.value))} className="w-full rounded-xl border border-slate-200 px-3 py-2 mt-1" />
                    </div>
                    <div>
                      <label className="text-slate-500">Credits / Visits</label>
                      <input type="number" min={1} value={pkgCredits} onChange={(e) => setPkgCredits(Number(e.target.value))} className="w-full rounded-xl border border-slate-200 px-3 py-2 mt-1" />
                    </div>
                    <div>
                      <label className="text-slate-500">Validity (days)</label>
                      <input type="number" min={7} value={pkgDays} onChange={(e) => setPkgDays(Number(e.target.value))} className="w-full rounded-xl border border-slate-200 px-3 py-2 mt-1" />
                    </div>
                  </div>
                  <input value={pkgDesc} onChange={(e) => setPkgDesc(e.target.value)} placeholder="Description / included items" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                  <button type="submit" className="w-full rounded-xl bg-emerald-600 py-2.5 text-xs font-semibold text-white hover:bg-emerald-700">
                    Create Package
                  </button>
                </form>
              </div>

              {/* Customer Directory & Available Packages */}
              <div className="lg:col-span-8 space-y-5">
                <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
                  <h3 className="font-bold text-slate-900">Saved Customers &amp; Assigned Packages</h3>
                  {customers.length === 0 ? (
                    <p className="text-xs text-slate-500 py-6 text-center">No saved customers yet. Add customer phone numbers on the left.</p>
                  ) : (
                    <div className="space-y-3">
                      {customers.map((c) => {
                        const waUrl = buildWhatsappLink(c.phone, `Hello ${c.name}, sharing an update from ${activeShop?.name || "our shop"}.`);
                        return (
                          <div key={c.id} className="rounded-xl border border-slate-200 p-4 space-y-2.5">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <div>
                                <div className="font-bold text-slate-900 text-sm">{c.name}</div>
                                <div className="text-xs text-slate-600">
                                  {c.phone} {c.vehicle_or_machine ? `· ${c.vehicle_or_machine}` : ""}
                                </div>
                                {c.notes && <div className="text-xs text-slate-500 mt-0.5">{c.notes}</div>}
                              </div>
                              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                                <a href={`tel:${c.phone.replace(/\s+/g, "")}`} className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50">
                                  <Phone className="h-3 w-3 text-blue-600" /> Call
                                </a>
                                {waUrl && (
                                  <a href={waUrl} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-700">
                                    <MessageCircle className="h-3 w-3" /> WhatsApp
                                  </a>
                                )}
                                <button
                                  onClick={() => {
                                    setAssignTargetCustomer(c);
                                    setAssignPkgId(packages[0]?.id || "");
                                  }}
                                  disabled={packages.length === 0}
                                  className="rounded-lg bg-blue-50 px-2.5 py-1 font-semibold text-blue-700 hover:bg-blue-100 disabled:opacity-40"
                                >
                                  + Assign Package
                                </button>
                                <button onClick={() => deleteCustomer(c.id)} className="rounded-lg p-1 text-slate-400 hover:text-red-600">
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>

                            {c.packages && c.packages.length > 0 && (
                              <div className="flex flex-wrap gap-2 pt-1">
                                {c.packages.map((cp) => (
                                  <div key={cp.id} className="inline-flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-1.5 text-xs">
                                    <span className="font-semibold text-emerald-900">{cp.package_name || "Package"}</span>
                                    <span className="text-emerald-700">
                                      {cp.credits_remaining}/{cp.credits_total} credits
                                      {cp.discount_pct ? ` · ${cp.discount_pct}% off` : ""}
                                    </span>
                                    {cp.credits_remaining > 0 && (
                                      <button
                                        onClick={() => redeemCredit(cp.id)}
                                        className="rounded-md bg-emerald-700 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-emerald-800"
                                      >
                                        Redeem 1
                                      </button>
                                    )}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
                  <h3 className="font-bold text-slate-900">Dealership Packages Catalog ({packages.length})</h3>
                  {packages.length === 0 ? (
                    <p className="text-xs text-slate-500">No packages created yet.</p>
                  ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                      {packages.map((p) => (
                        <div key={p.id} className="rounded-xl border border-slate-200 p-3 flex items-start justify-between gap-2">
                          <div>
                            <div className="font-bold text-slate-900">{p.name}</div>
                            <div className="text-slate-500 capitalize">
                              {p.package_type.replace(/_/g, " ")} · ₹{p.price} · {p.discount_pct}% discount · {p.credits_total} credits · {p.validity_days}d
                            </div>
                            {p.description && <div className="text-slate-600 mt-1">{p.description}</div>}
                          </div>
                          <button onClick={() => deletePackage(p.id)} className="text-slate-400 hover:text-red-600 p-1">
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {customerSubTab === "quotes" && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
              <h3 className="font-bold text-slate-900">Incoming Customer Availability &amp; Quote Requests</h3>
              {alerts.length === 0 ? (
                <p className="text-sm text-slate-500 py-8 text-center">No customer quote requests yet.</p>
              ) : (
                <div className="space-y-3">
                  {alerts.map((a) => {
                    const items = a.items && a.items.length > 0 ? a.items : null;
                    const isMulti = Boolean(a.is_multi_item || (items && items.length > 1));
                    const respStatus =
                      a.response_status ||
                      (a.status === "closed" || a.quote?.availability === "out_of_stock"
                        ? "not_available"
                        : a.quote?.availability === "partial"
                          ? "partial"
                          : a.status === "quoted" || a.quote
                            ? "available"
                            : "pending");
                    const badgeMeta =
                      respStatus === "available"
                        ? { label: "Available · Quoted", cls: "bg-emerald-100 text-emerald-700" }
                        : respStatus === "partial"
                          ? { label: "Partial · Quoted", cls: "bg-amber-100 text-amber-800" }
                          : respStatus === "not_available"
                            ? { label: "Not Available · Closed", cls: "bg-slate-200 text-slate-700" }
                            : { label: "Pending", cls: "bg-red-100 text-red-700" };
                    const waUrl = buildWhatsappLink(
                      a.contact_phone,
                      `Hello ${a.company_name}, regarding your inquiry on ${activeShop?.name || "our shop"} for ${a.part_name}${
                        a.quote?.unit_price != null ? ` (Quoted ₹${a.quote.unit_price}/unit, ${a.quote.condition || "OEM"})` : ""
                      }...`
                    );
                    return (
                      <div key={a.id} className="rounded-xl border border-slate-200 p-4 flex flex-wrap items-start justify-between gap-3">
                        <div className="space-y-2 flex-1 min-w-[260px] max-w-3xl">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${badgeMeta.cls}`}>
                              {badgeMeta.label}
                            </span>
                            {isMulti && items && (
                              <span className="rounded-full bg-blue-100 px-2.5 py-0.5 text-[10px] font-bold text-blue-800">
                                Multi-Item ({items.length} parts)
                              </span>
                            )}
                            <span className="font-bold text-slate-900 text-sm">
                              {a.company_name} — {isMulti ? `${items?.length || 1} requested parts` : `${a.quantity || 1}x ${a.part_name}`}
                              {!isMulti && a.model_number ? ` (${a.model_number})` : ""}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {new Date(a.created_at).toLocaleString()}
                            </span>
                          </div>

                          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
                            <span>
                              Customer: <strong className="text-slate-800">{a.company_name}</strong>
                            </span>
                            <span>
                              Phone: <strong className="text-slate-800">{a.contact_phone || "Not provided"}</strong>
                            </span>
                            {a.contact_email && (
                              <span>
                                Email: <strong className="text-slate-800">{a.contact_email}</strong>
                              </span>
                            )}
                          </div>

                          {items && items.length > 0 && (
                            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-2.5 space-y-1.5 text-xs">
                              <div className="text-[10px] font-bold uppercase tracking-wide text-slate-500">
                                Requested Parts ({items.length})
                              </div>
                              {items.map((it) => {
                                const itBadge =
                                  it.status === "available"
                                    ? "bg-emerald-100 text-emerald-800"
                                    : it.status === "partial"
                                      ? "bg-amber-100 text-amber-800"
                                      : it.status === "not_available"
                                        ? "bg-red-100 text-red-700"
                                        : "bg-slate-200 text-slate-700";
                                return (
                                  <div
                                    key={it.item_id}
                                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                                  >
                                    <div>
                                      <span className="font-semibold text-slate-900">
                                        {it.quantity}x {it.part_name}
                                      </span>
                                      {it.model_number && <span className="text-slate-500"> ({it.model_number})</span>}
                                      {it.product_details && <span className="text-slate-500"> · {it.product_details}</span>}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-2">
                                      {it.quote?.unit_price != null && (
                                        <span className="font-bold text-slate-900 tabular-nums">
                                          ₹{Number(it.quote.unit_price).toLocaleString()}
                                        </span>
                                      )}
                                      {it.quote?.brand && <span className="text-slate-600">{it.quote.brand}</span>}
                                      {it.quote?.condition && (
                                        <span className="text-slate-600 uppercase text-[10px]">{it.quote.condition}</span>
                                      )}
                                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${itBadge}`}>
                                        {it.status.replace(/_/g, " ")}
                                      </span>
                                    </div>
                                  </div>
                                );
                              })}
                            </div>
                          )}

                          {a.product_details && !isMulti && (
                            <div className="text-xs text-slate-700">
                              <strong>Details:</strong> {a.product_details}
                            </div>
                          )}
                          <pre className="whitespace-pre-wrap text-xs text-slate-600 font-sans bg-slate-50 rounded-xl p-3 border border-slate-100">
                            {a.message_body}
                          </pre>
                          {a.quote && (
                            <div
                              className={`rounded-lg border px-3 py-2 text-xs ${
                                respStatus === "not_available"
                                  ? "border-slate-200 bg-slate-100 text-slate-700"
                                  : "border-emerald-200 bg-emerald-50/60 text-emerald-900"
                              }`}
                            >
                              <strong>{respStatus === "not_available" ? "Closed:" : "Quote Sent:"}</strong>{" "}
                              <span className="capitalize">{respStatus.replace(/_/g, " ")}</span>
                              {a.quote.unit_price != null ? ` · ₹${Number(a.quote.unit_price).toLocaleString()}/unit` : ""}
                              {a.quote.brand ? ` · ${a.quote.brand}` : ""}
                              {a.quote.condition ? ` · ${a.quote.condition}` : ""}
                              {a.quote.delivery_text ? ` · ${a.quote.delivery_text}` : ""}
                              {a.quote.notes ? ` · ${a.quote.notes}` : ""}
                            </div>
                          )}
                        </div>
                        <div className="flex flex-col gap-2 text-xs">
                          <button
                            onClick={() => openReplyModal(a)}
                            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-2 font-semibold text-white hover:bg-blue-700"
                          >
                            <Send className="h-3.5 w-3.5" /> {a.quote ? "Update Quote" : "Send Quotes"}
                          </button>
                          {a.contact_phone && (
                            <a href={`tel:${a.contact_phone.replace(/\s+/g, "")}`} className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-200 px-3.5 py-2 font-medium text-slate-700 hover:bg-slate-50">
                              <Phone className="h-3.5 w-3.5" /> Call Customer
                            </a>
                          )}
                          {waUrl && (
                            <a href={waUrl} target="_blank" rel="noreferrer" className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 font-semibold text-white hover:bg-emerald-700">
                              <MessageCircle className="h-3.5 w-3.5" /> WhatsApp
                            </a>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {customerSubTab === "orders" && (
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-bold text-slate-900">Dealership Orders &amp; Fulfillment History</h3>
                  <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                    Paid: {orders.filter((o) => ["paid", "partial_paid", "ready_for_pickup", "shipped", "delivered", "completed"].includes(o.status)).length}
                  </span>
                  <span className="rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
                    Pending Payment: {orders.filter((o) => ["awaiting_payment_details", "awaiting_payment", "payment_claimed"].includes(o.status)).length}
                  </span>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <input value={carrier} onChange={(e) => setCarrier(e.target.value)} className="w-28 rounded-lg border px-2.5 py-1.5" placeholder="Carrier" />
                  <input value={trackNo} onChange={(e) => setTrackNo(e.target.value)} className="w-32 rounded-lg border px-2.5 py-1.5" placeholder="Tracking #" />
                </div>
              </div>
              {orders.length === 0 ? (
                <p className="text-xs text-slate-500 py-6 text-center">No customer orders yet.</p>
              ) : (
                <div className="space-y-3">
                  {orders.map((o) => {
                    const isCancelled = o.status === "cancelled";
                    const isCashPickup = o.payment_mode === "cash_on_pickup";
                    const isAdvancePaid = o.status === "partial_paid" && Number(o.paid_amount || 0) > 0;
                    const isFullPaid =
                      !isCancelled &&
                      (["paid", "ready_for_pickup", "shipped", "delivered", "completed"].includes(o.status) ||
                        o.payment_status === "paid" ||
                        (Number(o.total_amount || 0) > 0 && Number(o.paid_amount || 0) >= Number(o.total_amount || 0)));
                    const isOnlinePending = !isCancelled && !isCashPickup && !isFullPaid && !isAdvancePaid;

                    const paymentBadgeLabel = isCancelled
                      ? "Payment: CANCELLED"
                      : isFullPaid
                        ? "Payment: SUCCESS"
                        : isAdvancePaid
                          ? "Payment: ADVANCE PAID"
                          : isCashPickup
                            ? "Cash on Pickup"
                            : o.payment_status === "failed"
                              ? "Payment: FAILED"
                              : "Payment: PENDING";
                    const paymentBadgeCls = isCancelled || o.payment_status === "failed"
                      ? "bg-red-50 text-red-700 border-red-200"
                      : isFullPaid || isAdvancePaid
                        ? "bg-emerald-50 text-emerald-800 border-emerald-200"
                        : isCashPickup
                          ? "bg-slate-100 text-slate-700 border-slate-200"
                          : "bg-amber-50 text-amber-800 border-amber-200";

                    const canFulfill = !isCancelled && (isCashPickup || isFullPaid || isAdvancePaid);
                    const stage = o.tracking_stage || "order_placed";
                    const customerWa = buildWhatsappLink(
                      o.buyer_phone,
                      `Hello ${o.buyer_name || "Customer"}, update regarding your order ${o.order_code || o.id.slice(0, 8)} (${o.part_name || "parts"}) at ${activeShop?.name || "our shop"}.`
                    );

                    return (
                      <div key={o.id} className="rounded-xl border border-slate-200 p-4 flex flex-wrap items-start justify-between gap-3 text-xs">
                        <div className="space-y-1.5 flex-1 min-w-[260px]">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-bold text-slate-900 text-sm">
                              {o.order_code || `#${o.id.slice(0, 8)}`} · {o.part_name || "Parts"} (Qty {o.quantity})
                            </span>
                            <span className={`rounded-full border px-2.5 py-0.5 font-semibold ${paymentBadgeCls}`}>
                              {paymentBadgeLabel}
                            </span>
                            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold capitalize text-slate-700">
                              Stage: {stage.replace(/_/g, " ")}
                            </span>
                            {o.pickup_code && (
                              <span className="font-mono rounded bg-amber-50 border border-amber-200 px-2 py-0.5 text-amber-800">
                                Code: {o.pickup_code}
                              </span>
                            )}
                          </div>

                          <div className="text-slate-700 flex flex-wrap items-center gap-x-3 gap-y-1">
                            <span>
                              Customer: <strong>{o.buyer_name || o.buyer_company || "Customer"}</strong>
                              {o.buyer_company && o.buyer_name && o.buyer_company !== o.buyer_name ? ` (${o.buyer_company})` : ""}
                            </span>
                            {o.buyer_phone && (
                              <span>
                                Contact: <strong className="font-mono">{o.buyer_phone}</strong>
                              </span>
                            )}
                            <span className="text-slate-400">
                              Ordered: {new Date(o.created_at).toLocaleString()}
                            </span>
                          </div>

                          {o.items && o.items.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {o.items.map((it, idx) => (
                                <span key={idx} className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-700">
                                  {it.quantity}x {it.part_name}
                                  {it.model_number ? ` (${it.model_number})` : ""}
                                  {it.condition ? ` · ${it.condition}` : ""} — ₹{Number(it.line_total).toLocaleString()}
                                </span>
                              ))}
                            </div>
                          )}

                          <div className="text-slate-600">
                            Total: <strong>₹{Number(o.total_amount).toLocaleString()}</strong> · Paid: ₹{Number(o.paid_amount || 0).toLocaleString()} · Balance: ₹{Number(o.balance_due || 0).toLocaleString()} ·{" "}
                            {o.fulfilment_type === "pickup" ? `Pickup (${o.pickup_window || "Store Hours"})` : `Delivery to ${o.delivery_address}`}
                          </div>
                          {isOnlinePending && (
                            <div className="text-[11px] text-amber-700 font-medium">
                              Awaiting customer online payment verification before order acceptance / fulfillment.
                            </div>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {o.buyer_phone && (
                            <a
                              href={`tel:${o.buyer_phone.replace(/\s+/g, "")}`}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                            >
                              <Phone className="h-3 w-3 text-blue-600" /> Call
                            </a>
                          )}
                          {customerWa && (
                            <a
                              href={customerWa}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 font-semibold text-emerald-800 hover:bg-emerald-100"
                            >
                              <MessageCircle className="h-3 w-3" /> WhatsApp
                            </a>
                          )}
                          {Number(o.balance_due || 0) > 0 && !isCancelled && (
                            <button
                              onClick={() => verifyCashCollected(o.id)}
                              className="rounded-lg bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-700"
                            >
                              Mark Balance Paid
                            </button>
                          )}
                          {(stage === "order_placed" || stage === "payment_confirmed") && !isCancelled && (
                            <button
                              disabled={!canFulfill}
                              title={!canFulfill ? "Wait for online payment verification first" : undefined}
                              onClick={() => updateOrderStage(o.id, "accepted")}
                              className="rounded-lg bg-slate-900 px-3 py-1.5 font-semibold text-white hover:bg-slate-800 disabled:opacity-40 disabled:cursor-not-allowed"
                            >
                              Accept Order
                            </button>
                          )}
                          {stage === "accepted" && !isCancelled && (
                            <button
                              disabled={!canFulfill}
                              onClick={() => updateOrderStage(o.id, "processing")}
                              className="rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-700 disabled:opacity-40 disabled:cursor-not-allowed"
                            >
                              Mark Processing
                            </button>
                          )}
                          {o.fulfilment_type === "pickup" &&
                            ["order_placed", "payment_confirmed", "accepted", "processing"].includes(stage) &&
                            !isCancelled && (
                              <button
                                disabled={!canFulfill}
                                title={!canFulfill ? "Wait for online payment verification first" : undefined}
                                onClick={() => updateOrderStage(o.id, "ready_for_pickup")}
                                className="rounded-lg bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed"
                              >
                                Ready for Pickup
                              </button>
                            )}
                          {o.fulfilment_type !== "pickup" &&
                            ["order_placed", "payment_confirmed", "accepted", "processing"].includes(stage) &&
                            !isCancelled && (
                              <button
                                disabled={!canFulfill}
                                title={!canFulfill ? "Wait for online payment verification first" : undefined}
                                onClick={() => updateOrderStage(o.id, "out_for_delivery")}
                                className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed"
                              >
                                <Truck className="h-3.5 w-3.5" /> Out for Delivery
                              </button>
                            )}
                          {stage !== "completed" && !isCancelled && (
                            <button
                              disabled={!canFulfill}
                              title={!canFulfill ? "Wait for online payment verification first" : undefined}
                              onClick={() => updateOrderStage(o.id, "completed")}
                              className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:opacity-40 disabled:cursor-not-allowed"
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" /> Delivered / Complete
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {activeId && activeSection === "stock" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-5">
            <div>
              <h3 className="font-bold text-slate-900 mb-3">CSV Stock Upload (Add / Remove)</h3>
              <div className="space-y-2.5 text-xs">
                <label className="block font-medium text-slate-600">CSV Action Mode</label>
                <select
                  value={csvMode}
                  onChange={(e) => setCsvMode(e.target.value as any)}
                  className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
                >
                  <option value="add">Add Items from CSV</option>
                  <option value="replace">Replace Entire Stock from CSV</option>
                  <option value="remove">Remove Matching Items via CSV</option>
                </select>
                <label className="flex items-center justify-center gap-2 rounded-xl border-2 border-dashed border-blue-400 bg-blue-50/50 py-3 font-semibold text-blue-700 cursor-pointer hover:bg-blue-50">
                  <Upload className="h-4 w-4" />
                  {csvMode === "remove" ? "Upload CSV to Remove Items" : "Upload CSV Stock Sheet"}
                  <input type="file" accept=".csv,.txt" className="hidden" onChange={uploadCsvStock} />
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={downloadSampleCsv}
                    className="inline-flex items-center justify-center gap-1 rounded-xl border border-slate-200 py-2 font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5" /> Sample CSV
                  </button>
                  <button
                    type="button"
                    onClick={downloadExportCsv}
                    className="inline-flex items-center justify-center gap-1 rounded-xl border border-slate-200 py-2 font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <Download className="h-3.5 w-3.5" /> Export CSV
                  </button>
                </div>
              </div>
            </div>

            <div className="border-t pt-4">
              <h3 className="font-bold text-slate-900 mb-3">Add Single Item</h3>
              <form onSubmit={addInventory} className="space-y-2.5 text-sm">
                <input required value={partName} onChange={(e) => setPartName(e.target.value)} placeholder="Part Name (e.g. Car Brake Pad)" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
                <div className="grid grid-cols-2 gap-2">
                  <input value={modelNo} onChange={(e) => setModelNo(e.target.value)} placeholder="Model / SKU" className="rounded-xl border border-slate-200 px-3 py-2" />
                  <input value={brand} onChange={(e) => setBrand(e.target.value)} placeholder="Brand (Bosch)" className="rounded-xl border border-slate-200 px-3 py-2" />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <input value={category} onChange={(e) => setCategory(e.target.value)} placeholder="Category (auto_parts)" className="rounded-xl border border-slate-200 px-3 py-2" />
                  <select value={itemCondition} onChange={(e) => setItemCondition(e.target.value as any)} className="rounded-xl border border-slate-200 bg-white px-2 py-2">
                    <option value="new">New</option>
                    <option value="used">Used</option>
                    <option value="surplus">Surplus</option>
                    <option value="refurbished">Refurbished</option>
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <input type="number" min={0} value={qty} onChange={(e) => setQty(Number(e.target.value))} placeholder="Qty" className="rounded-xl border border-slate-200 px-3 py-2" />
                  <input type="number" min={0} value={price} onChange={(e) => setPrice(Number(e.target.value))} placeholder="Price (₹)" className="rounded-xl border border-slate-200 px-3 py-2" />
                </div>
                <input value={itemDesc} onChange={(e) => setItemDesc(e.target.value)} placeholder="Description / Vehicle fitment (optional)" className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs" />
                <input value={itemImgUrl} onChange={(e) => setItemImgUrl(e.target.value)} placeholder="Image URL (optional)" className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs" />
                <button type="submit" className="w-full rounded-xl bg-slate-900 py-2.5 text-xs font-semibold text-white hover:bg-slate-800">
                  Add Item
                </button>
              </form>
            </div>
          </div>

          <div className="lg:col-span-2 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-bold text-slate-900">Stock Database ({filteredInventory.length} items)</h3>
              <div className="relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400" />
                <input
                  value={stockSearch}
                  onChange={(e) => setStockSearch(e.target.value)}
                  placeholder="Filter stock..."
                  className="rounded-xl border border-slate-200 pl-8 pr-3 py-1.5 text-xs"
                />
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b text-slate-500">
                  <tr>
                    <th className="py-2">Part Name</th>
                    <th>Model</th>
                    <th>Brand</th>
                    <th>Condition</th>
                    <th>Qty</th>
                    <th>Price</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {filteredInventory.map((it) => (
                    <tr key={it.id} className="hover:bg-slate-50">
                      <td className="py-2.5 font-semibold text-slate-900">{it.part_name}</td>
                      <td className="text-slate-600">{it.model_number || "—"}</td>
                      <td className="text-slate-600">{it.manufacturer || "—"}</td>
                      <td className="capitalize text-slate-600">{it.condition || "new"}</td>
                      <td className={it.quantity <= 5 ? "text-red-600 font-bold" : "font-medium"}>{it.quantity ?? "—"}</td>
                      <td>{it.unit_price != null ? `₹${it.unit_price}` : "—"}</td>
                      <td className="text-right whitespace-nowrap">
                        <button onClick={() => setEditingItem({ ...it })} className="text-blue-600 hover:text-blue-800 p-1 mr-1" title="Edit item">
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                        <button onClick={() => deleteInventory(it.id)} className="text-red-500 hover:text-red-700 p-1" title="Remove item">
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {activeId && activeSection === "profile" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <form onSubmit={saveShopProfile} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3.5 text-sm">
            <h3 className="font-bold text-slate-900">Shop Profile &amp; Fulfillment Policies</h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">Shop Name</label>
                <input value={pName} onChange={(e) => setPName(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">Primary WhatsApp / Phone</label>
                <input value={pPhone} onChange={(e) => setPPhone(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Additional Contact Numbers (comma-separated)</label>
              <input value={pExtraPhones} onChange={(e) => setPExtraPhones(e.target.value)} placeholder="+91 98220 00001" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">Shop Email</label>
                <input value={pEmail} onChange={(e) => setPEmail(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">Pickup Hours / Window</label>
                <input value={pickupWindowText} onChange={(e) => setPickupWindowText(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
              </div>
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Shop Address</label>
              <input value={pAddress} onChange={(e) => setPAddress(e.target.value)} className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Shop Categories / Specialties</label>
              <textarea rows={2} value={pDesc} onChange={(e) => setPDesc(e.target.value)} placeholder="Car brake pads, oil filters, bearings, electrical parts..." className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>

            <div className="border-t pt-3 space-y-2.5 text-xs">
              <div className="font-semibold text-slate-700">Delivery, Payment &amp; Cancellation Policy</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="flex items-center gap-2 rounded-xl border p-2.5 cursor-pointer">
                  <input type="checkbox" checked={offersDelivery} onChange={(e) => setOffersDelivery(e.target.checked)} />
                  <span>Offer Local Delivery</span>
                </label>
                <label className="flex items-center gap-2 rounded-xl border p-2.5 cursor-pointer">
                  <input type="checkbox" checked={acceptsCashPickup} onChange={(e) => setAcceptsCashPickup(e.target.checked)} />
                  <span>Accept Cash on Pickup</span>
                </label>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div>
                  <label className="text-slate-600">Default Delivery Fee (₹)</label>
                  <input type="number" min={0} value={defaultDeliveryFee} onChange={(e) => setDefaultDeliveryFee(Number(e.target.value))} className="w-full rounded-xl border px-2.5 py-1.5 mt-1" />
                </div>
                <div>
                  <label className="text-slate-600">Partial Deposit %</label>
                  <input type="number" min={5} max={95} value={partialPct} onChange={(e) => setPartialPct(Number(e.target.value))} className="w-full rounded-xl border px-2.5 py-1.5 mt-1" />
                </div>
                <div>
                  <label className="text-slate-600">Cancellation Policy</label>
                  <select value={cancelPolicy} onChange={(e) => setCancelPolicy(e.target.value as any)} className="w-full rounded-xl border bg-white px-2 py-1.5 mt-1">
                    <option value="free_before_dispatch">Free before dispatch</option>
                    <option value="no_cancel_after_ready">No cancel after ready</option>
                    <option value="fee_10_pct">10% cancellation fee</option>
                  </select>
                </div>
              </div>
              <label className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50/50 p-3 cursor-pointer">
                <input type="checkbox" checked={pOptIn} onChange={(e) => setPOptIn(e.target.checked)} />
                <span>Receive customer quote &amp; order notifications on WhatsApp</span>
              </label>
            </div>

            <button type="submit" className="rounded-xl bg-blue-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-blue-700">
              Save Dealership Profile
            </button>
          </form>

          {/* Business KYC Verification */}
          <form onSubmit={submitKyc} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-4 text-sm h-fit">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-bold text-slate-900">
                <ShieldCheck className="h-5 w-5 text-emerald-600" /> Business &amp; KYC Verification
              </div>
              {activeShop && (
                <VerifiedBadge
                  verified={Boolean(activeShop.verified || activeShop.kyc_status === "verified")}
                  badge={activeShop.verification_badge}
                />
              )}
            </div>
            <p className="text-xs text-slate-500">
              Complete business KYC with your GSTIN and shop license to earn the Verified Shop badge on buyer search cards and quotes.
            </p>
            <div>
              <label className="block text-xs text-slate-600 mb-1">GSTIN Number *</label>
              <input required value={gstin} onChange={(e) => setGstin(e.target.value)} placeholder="27ABCDE1234F1Z5" className="w-full rounded-xl border border-slate-200 px-3 py-2 uppercase" />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Shop Act / Trade License Number *</label>
              <input required value={licenseNo} onChange={(e) => setLicenseNo(e.target.value)} placeholder="MH-PUNE-2024-99102" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">Verification Badge Label</label>
              <select value={preferredBadge} onChange={(e) => setPreferredBadge(e.target.value as any)} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2">
                <option value="Verified Shop">Verified Shop</option>
                <option value="Trusted Seller">Trusted Seller</option>
              </select>
            </div>
            <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs text-slate-600">
              Current KYC Status: <strong className="uppercase text-slate-900">{activeShop?.kyc_status || "unverified"}</strong>
            </div>
            <button type="submit" className="w-full rounded-xl bg-emerald-600 py-2.5 text-xs font-semibold text-white hover:bg-emerald-700">
              Submit Business Verification
            </button>
          </form>
        </div>
      )}

      {/* Assign Package Modal */}
      {assignTargetCustomer && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <form onSubmit={assignPackage} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-4">
            <h3 className="font-bold text-slate-900">Assign Package to {assignTargetCustomer.name}</h3>
            <select value={assignPkgId} onChange={(e) => setAssignPkgId(e.target.value)} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm">
              {packages.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} (₹{p.price} · {p.credits_total} credits)
                </option>
              ))}
            </select>
            <div className="flex justify-end gap-2 text-xs">
              <button type="button" onClick={() => setAssignTargetCustomer(null)} className="rounded-xl border px-4 py-2">Cancel</button>
              <button type="submit" className="rounded-xl bg-blue-600 px-4 py-2 font-semibold text-white">Assign Package</button>
            </div>
          </form>
        </div>
      )}

      {/* Edit Inventory Item Modal */}
      {editingItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <form onSubmit={saveEditInventory} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3 text-sm">
            <h3 className="font-bold text-slate-900">Edit Product: {editingItem.part_name}</h3>
            <input required value={editingItem.part_name} onChange={(e) => setEditingItem({ ...editingItem, part_name: e.target.value })} placeholder="Part Name" className="w-full rounded-xl border border-slate-200 px-3 py-2" />
            <div className="grid grid-cols-2 gap-2">
              <input value={editingItem.model_number || ""} onChange={(e) => setEditingItem({ ...editingItem, model_number: e.target.value })} placeholder="Model / SKU" className="rounded-xl border border-slate-200 px-3 py-2" />
              <input value={editingItem.manufacturer || ""} onChange={(e) => setEditingItem({ ...editingItem, manufacturer: e.target.value })} placeholder="Brand" className="rounded-xl border border-slate-200 px-3 py-2" />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <input type="number" min={0} value={editingItem.quantity ?? ""} onChange={(e) => setEditingItem({ ...editingItem, quantity: e.target.value })} placeholder="Qty" className="rounded-xl border border-slate-200 px-3 py-2" />
              <input type="number" min={0} value={editingItem.unit_price ?? ""} onChange={(e) => setEditingItem({ ...editingItem, unit_price: e.target.value })} placeholder="Price (₹)" className="rounded-xl border border-slate-200 px-3 py-2" />
              <select value={editingItem.condition || "new"} onChange={(e) => setEditingItem({ ...editingItem, condition: e.target.value })} className="rounded-xl border border-slate-200 bg-white px-2 py-2">
                <option value="new">New</option>
                <option value="used">Used</option>
                <option value="surplus">Surplus</option>
                <option value="refurbished">Refurbished</option>
              </select>
            </div>
            <textarea rows={2} value={editingItem.description || ""} onChange={(e) => setEditingItem({ ...editingItem, description: e.target.value })} placeholder="Product description" className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs" />
            <input value={editingItem.image_url || ""} onChange={(e) => setEditingItem({ ...editingItem, image_url: e.target.value })} placeholder="Image URL (optional)" className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs" />
            <div className="flex justify-end gap-2 text-xs">
              <button type="button" onClick={() => setEditingItem(null)} className="rounded-xl border px-4 py-2">Cancel</button>
              <button type="submit" className="rounded-xl bg-blue-600 px-4 py-2 font-semibold text-white">Save Changes</button>
            </div>
          </form>
        </div>
      )}

      {/* Reply to Quote Request Modal (Conditional Form) */}
      {replyAlert && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white p-5 shadow-xl space-y-4">
            <div>
              <h3 className="font-bold text-slate-900 text-base">Send Quotes to {replyAlert.company_name}</h3>
              <p className="text-xs text-slate-500 mt-0.5">
                {replyAlert.is_multi_item || (replyAlert.items && replyAlert.items.length > 1)
                  ? `Multi-item request (${replyAlert.items?.length || 1} parts) · Contact: ${replyAlert.contact_phone || "Not provided"}`
                  : `For: ${replyAlert.part_name} (Req Qty: ${replyAlert.quantity || 1}) · Contact: ${replyAlert.contact_phone || "Not provided"}`}
              </p>
            </div>
            <form onSubmit={submitAlertReply} className="space-y-3 text-sm">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Availability Status</label>
                <div className="grid grid-cols-3 gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => setQAvail("in_stock")}
                    className={`rounded-xl border px-3 py-2 font-semibold transition ${
                      qAvail === "in_stock"
                        ? "border-emerald-600 bg-emerald-600 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    Available
                  </button>
                  <button
                    type="button"
                    onClick={() => setQAvail("partial")}
                    className={`rounded-xl border px-3 py-2 font-semibold transition ${
                      qAvail === "partial"
                        ? "border-amber-500 bg-amber-500 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    Partial
                  </button>
                  <button
                    type="button"
                    onClick={() => setQAvail("out_of_stock")}
                    className={`rounded-xl border px-3 py-2 font-semibold transition ${
                      qAvail === "out_of_stock"
                        ? "border-red-600 bg-red-600 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    Not Available
                  </button>
                </div>
              </div>

              {qAvail === "out_of_stock" ? (
                <div className="rounded-xl border border-red-200 bg-red-50/70 p-3.5 text-xs text-red-900">
                  <strong>Option 1 — Not Available:</strong> Marking this request as Not Available will close it immediately without asking for extra quote details.
                </div>
              ) : (
                <>
                  {(replyAlert.is_multi_item || (replyAlert.items && replyAlert.items.length > 1)) && qItemDrafts.length > 0 ? (
                    <div className="space-y-2.5">
                      <div className="text-xs font-semibold text-slate-700">
                        Per-Item Quote Breakdown ({qItemDrafts.length} parts)
                      </div>
                      {qItemDrafts.map((draft, idx) => (
                        <div key={draft.item_id} className="rounded-xl border border-slate-200 bg-slate-50/60 p-3 space-y-2 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              <span className="font-bold text-slate-900">
                                {draft.quantity}x {draft.part_name}
                              </span>
                              {draft.model_number && <span className="text-slate-500"> ({draft.model_number})</span>}
                              {draft.product_details && <div className="text-[11px] text-slate-500">{draft.product_details}</div>}
                            </div>
                            <select
                              value={draft.status}
                              onChange={(e) => {
                                const nextSt = e.target.value as "available" | "partial" | "not_available";
                                setQItemDrafts((prev) =>
                                  prev.map((x, i) => (i === idx ? { ...x, status: nextSt } : x))
                                );
                              }}
                              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold"
                            >
                              <option value="available">Available</option>
                              <option value="partial">Partial</option>
                              <option value="not_available">Not Available</option>
                            </select>
                          </div>

                          {draft.status !== "not_available" && (
                            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 pt-1">
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Price (₹) *</label>
                                <input
                                  type="number"
                                  min={0}
                                  required
                                  value={draft.unit_price}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, unit_price: v } : x)));
                                  }}
                                  placeholder="e.g. 1250"
                                  className="w-full rounded-lg border bg-white px-2.5 py-1.5"
                                />
                              </div>
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Part Condition</label>
                                <select
                                  value={draft.condition}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, condition: v } : x)));
                                  }}
                                  className="w-full rounded-lg border bg-white px-2 py-1.5"
                                >
                                  <option value="oem">OEM</option>
                                  <option value="aftermarket">Aftermarket</option>
                                  <option value="used">Used</option>
                                  <option value="new">New</option>
                                  <option value="refurbished">Refurbished</option>
                                  <option value="surplus">Surplus</option>
                                </select>
                              </div>
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Brand</label>
                                <input
                                  value={draft.brand}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, brand: v } : x)));
                                  }}
                                  placeholder="Bosch / Valeo / SKF"
                                  className="w-full rounded-lg border bg-white px-2.5 py-1.5"
                                />
                              </div>
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Avail Qty</label>
                                <input
                                  type="number"
                                  min={0}
                                  value={draft.stock_quantity}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, stock_quantity: v } : x)));
                                  }}
                                  className="w-full rounded-lg border bg-white px-2.5 py-1.5"
                                />
                              </div>
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Delivery Time / ETA</label>
                                <input
                                  value={draft.delivery_text}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, delivery_text: v } : x)));
                                  }}
                                  placeholder="Same day / 2 days"
                                  className="w-full rounded-lg border bg-white px-2.5 py-1.5"
                                />
                              </div>
                              <div>
                                <label className="block text-[11px] text-slate-600 mb-0.5">Warranty (mo)</label>
                                <input
                                  type="number"
                                  min={0}
                                  value={draft.warranty_months}
                                  onChange={(e) => {
                                    const v = e.target.value;
                                    setQItemDrafts((prev) => prev.map((x, i) => (i === idx ? { ...x, warranty_months: v } : x)));
                                  }}
                                  className="w-full rounded-lg border bg-white px-2.5 py-1.5"
                                />
                              </div>
                            </div>
                          )}
                        </div>
                      ))}

                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Delivery Fee (₹)</label>
                          <input type="number" min={0} value={qShipping} onChange={(e) => setQShipping(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Pickup Window</label>
                          <input value={qPickupWin} onChange={(e) => setQPickupWin(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Validity</label>
                          <select value={qTtlHours} onChange={(e) => setQTtlHours(Number(e.target.value))} className="w-full rounded-xl border bg-white px-2 py-2">
                            <option value={24}>24 hours</option>
                            <option value={36}>36 hours</option>
                            <option value={48}>48 hours</option>
                          </select>
                        </div>
                      </div>
                      <div>
                        <label className="block text-xs text-slate-600 mb-1">Notes / Warranty Summary</label>
                        <textarea rows={2} value={qNotes} onChange={(e) => setQNotes(e.target.value)} className="w-full rounded-xl border px-3 py-2 text-xs" />
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Part Condition</label>
                          <select value={qCondition} onChange={(e) => setQCondition(e.target.value)} className="w-full rounded-xl border bg-white px-2.5 py-2">
                            <option value="oem">OEM</option>
                            <option value="aftermarket">Aftermarket</option>
                            <option value="used">Used</option>
                            <option value="new">New</option>
                            <option value="refurbished">Refurbished</option>
                            <option value="surplus">Surplus</option>
                          </select>
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Brand</label>
                          <input value={qBrand} onChange={(e) => setQBrand(e.target.value)} placeholder="Bosch / Valeo / SKF" className="w-full rounded-xl border px-3 py-2" />
                        </div>
                      </div>
                      <div className="grid grid-cols-3 gap-2">
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Price (₹) *</label>
                          <input type="number" min={0} required value={qPrice} onChange={(e) => setQPrice(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Avail Qty</label>
                          <input type="number" min={0} value={qStockQty} onChange={(e) => setQStockQty(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Delivery Fee (₹)</label>
                          <input type="number" min={0} value={qShipping} onChange={(e) => setQShipping(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                      </div>
                      <div className="grid grid-cols-3 gap-2">
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Delivery Days</label>
                          <input type="number" min={0} value={qDays} onChange={(e) => setQDays(e.target.value)} className="w-full rounded-xl border px-2.5 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Delivery Time / ETA</label>
                          <input value={qDeliveryText} onChange={(e) => setQDeliveryText(e.target.value)} placeholder="Same day / Tomorrow" className="w-full rounded-xl border px-2.5 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Warranty (mo)</label>
                          <input type="number" min={0} value={qWarranty} onChange={(e) => setQWarranty(Number(e.target.value))} className="w-full rounded-xl border px-2.5 py-2" />
                        </div>
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Pickup Window</label>
                          <input value={qPickupWin} onChange={(e) => setQPickupWin(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                        </div>
                        <div>
                          <label className="block text-xs text-slate-600 mb-1">Validity</label>
                          <select value={qTtlHours} onChange={(e) => setQTtlHours(Number(e.target.value))} className="w-full rounded-xl border bg-white px-2 py-2">
                            <option value={24}>24 hours</option>
                            <option value={36}>36 hours</option>
                            <option value={48}>48 hours</option>
                          </select>
                        </div>
                      </div>
                      <div>
                        <label className="block text-xs text-slate-600 mb-1">Notes &amp; Warranty Details</label>
                        <textarea rows={2} value={qNotes} onChange={(e) => setQNotes(e.target.value)} className="w-full rounded-xl border px-3 py-2" />
                      </div>
                    </>
                  )}
                </>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <button type="button" onClick={() => setReplyAlert(null)} className="rounded-xl border px-4 py-2 text-xs">Cancel</button>
                <button
                  type="submit"
                  className={`rounded-xl px-4 py-2 text-xs font-semibold text-white ${
                    qAvail === "out_of_stock" ? "bg-red-600 hover:bg-red-700" : "bg-blue-600 hover:bg-blue-700"
                  }`}
                >
                  {qAvail === "out_of_stock" ? "Mark Not Available & Close" : "Send Quote"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
