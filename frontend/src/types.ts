export interface Location {
  lat: number;
  lng: number;
}

export interface PartRequest {
  part_name?: string | null;
  category?: string | null;
  manufacturer?: string | null;
  model_number?: string | null;
  specifications: Record<string, string>;
  dimensions?: string | null;
  quantity?: number | null;
  condition: "new" | "used" | "any";
  urgency: "critical" | "high" | "normal";
  max_budget?: number | null;
  input_method: "text" | "voice" | "image";
}

export interface InventoryItem {
  id?: string;
  part_name: string;
  model_number?: string | null;
  manufacturer?: string | null;
  category?: string | null;
  quantity?: number | null;
  unit_price?: number | null;
  condition?: string;
  match_type?: string;
  source?: string;
}

export interface Recommendation {
  result_id?: string | null;
  id?: string;
  supplier_id: string;
  name: string;
  supplier_type?: string;
  address?: string | null;
  description?: string | null;
  phone?: string | null;
  phone_available?: boolean;
  lat: number;
  lng: number;
  rating?: number | null;
  review_count?: number | null;
  distance_m: number;
  travel_time_s?: number | null;
  travel_distance_m?: number | null;
  source: "registered" | "google_maps" | "both";
  verified_supplier: boolean;
  verified?: boolean;
  kyc_status?: string;
  verification_badge?: string | null;
  inventory_status?: "verified_stock_listing" | "similar_item_listed" | "unconfirmed";
  stock_status?: "registry_listed" | "unconfirmed";
  inventory?: InventoryItem[];
  contact_status?: "not_contacted" | "contacted" | "quoted" | "declined";
  maps_url?: string | null;
  directions_url?: string | null;
  ask_confirmation_prompt?: string | null;
  offers_delivery?: boolean;
  default_delivery_fee?: number | null;
  pickup_window_text?: string | null;
  accepts_cash_on_pickup?: boolean;
  partial_payment_pct?: number | null;
  cancellation_policy?: string | null;
  is_sponsored?: boolean;
  ad_headline?: string | null;
  relevance?: number;
  rank?: number;
}

export interface MapMarker {
  id?: string;
  supplier_id?: string;
  rank?: number;
  title: string;
  position: Location;
  source: string;
  inventory_status?: string;
  verified_supplier: boolean;
  kyc_status?: string;
  verification_badge?: string | null;
  phone?: string | null;
  address?: string | null;
  distance_m: number;
  travel_time_s?: number | null;
  maps_url?: string | null;
  directions_url?: string | null;
  pin_type: string;
}

export interface MapPayload {
  center: Location;
  radius_km: number;
  zoom: number;
  markers: MapMarker[];
}

export interface ComparisonQuoteItem {
  quotation_id: string;
  selected_supplier_id: string;
  supplier_id: string;
  name: string;
  phone?: string | null;
  address?: string | null;
  verified_supplier: boolean;
  verification_badge?: string | null;
  availability: string;
  stock_quantity?: number | null;
  eligible: boolean;
  ineligible_reason?: string | null;
  unit_price?: number | null;
  quantity: number;
  shipping_cost?: number | null;
  total_cost?: number | null;
  total_excludes_shipping?: boolean;
  brand?: string | null;
  condition?: string | null;
  warranty_months?: number | null;
  delivery_days?: number | null;
  delivery_text?: string | null;
  pickup_window?: string | null;
  offers_delivery: boolean;
  accepts_cash_on_pickup: boolean;
  partial_payment_pct?: number | null;
  cancellation_policy?: string | null;
  distance_m: number;
  travel_time_s?: number | null;
  rating?: number | null;
  review_count?: number | null;
  quality_evidence: string[];
  spec_match: string;
  expires_at?: string | null;
  expired?: boolean;
  favorited?: boolean;
  overall: number;
}

export interface TrackingStageEntry {
  stage: string;
  label: string;
  timestamp: string;
  note?: string | null;
  actor?: string | null;
}

export interface OrderRecord {
  id: string;
  order_code?: string;
  pickup_code?: string;
  session_id: string;
  supplier_id: string;
  supplier_name?: string;
  supplier_phone?: string | null;
  supplier_address?: string | null;
  maps_url?: string | null;
  navigation_url?: string | null;
  part_name?: string | null;
  model_number?: string | null;
  quotation_id: string;
  status: string;
  tracking_stage?: string;
  status_timeline?: TrackingStageEntry[];
  fulfilment_type: "pickup" | "courier" | "delivery";
  pickup_window?: string | null;
  delivery_eta?: string | null;
  delivery_address?: string | null;
  quantity: number;
  unit_price: number;
  shipping_cost: number;
  total_amount: number;
  payable_now_amount?: number;
  paid_amount?: number;
  balance_due?: number;
  payment_mode?: string;
  currency: string;
  cancellation_policy?: string | null;
  refund_amount?: number | null;
  refund_status?: string | null;
  created_at: string;
}

export interface AppNotification {
  id: string;
  user_id: string;
  kind: string;
  title: string;
  body: string;
  ref_id?: string | null;
  read: boolean;
  created_at: string;
}

export interface DealerAlert {
  id: string;
  supplier_id: string;
  session_id?: string;
  selected_supplier_id?: string;
  company_name: string;
  contact_phone?: string | null;
  part_name: string;
  model_number?: string | null;
  quantity?: number | null;
  message_body: string;
  fulfilment_preference?: string | null;
  status: "new" | "viewed" | "quoted" | "contacted" | "closed";
  created_at: string;
}

export interface DealerCustomerPackage {
  id: string;
  package_id: string;
  package_name?: string;
  package_type?: string;
  discount_pct?: number;
  credits_remaining: number;
  credits_total: number;
  expires_at: string;
  status: string;
  notes?: string | null;
}

export interface DealerCustomer {
  id: string;
  supplier_id: string;
  name: string;
  phone: string;
  email?: string | null;
  vehicle_or_machine?: string | null;
  notes?: string | null;
  packages: DealerCustomerPackage[];
  created_at: string;
}

export interface DealerPackage {
  id: string;
  supplier_id: string;
  name: string;
  package_type: "service" | "bulk_discount" | "fleet_tier";
  description?: string | null;
  price: number;
  discount_pct: number;
  credits_total: number;
  validity_days: number;
  active: boolean;
}

export interface CompanyListing {
  id: string;
  seller_user_id?: string;
  supplier_id?: string | null;
  company_name: string;
  contact_phone?: string | null;
  part_name: string;
  model_number?: string | null;
  manufacturer?: string | null;
  category?: string | null;
  condition: "new" | "used" | "refurbished";
  quantity: number;
  unit_price: number;
  currency: string;
  description?: string | null;
  lat?: number | null;
  lng?: number | null;
  address?: string | null;
  distance_m?: number;
  distance_band?: string;
  visibility?: "public" | "private";
  status: "active" | "sold" | "paused";
  created_at: string;
}

export interface UserProfile {
  id: string;
  full_name?: string | null;
  phone?: string | null;
  email?: string | null;
  role: "buyer" | "supplier" | "admin";
  company_id?: string | null;
}
