import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { MarkerClusterGroup } from "leaflet.markercluster";
import "leaflet/dist/leaflet.css";
import "leaflet.markercluster/dist/MarkerCluster.Default.css";
import { Compass, ExternalLink, Maximize2, MapPin, Navigation } from "lucide-react";
import { apiFetch } from "../api";
import { Location, MapMarker, MapPayload } from "../types";
import { VerifiedBadge } from "./PickupQrCode";

interface Props {
  mapData: MapPayload | null;
  userLocation: Location;
  selectedSupplierId?: string | null;
  selectionNonce?: number;
  onSelectMarker?: (supplierId: string) => void;
}

declare global {
  interface Window {
    google?: any;
    gm_authFailure?: () => void;
  }
}

const PIN_COLORS: Record<string, { bg: string; label: string }> = {
  verified_stock: { bg: "#059669", label: "Exact Stock" },
  connected_shop: { bg: "#059669", label: "Registered Shop" },
  similar_stock: { bg: "#d97706", label: "Similar Part" },
  maps_listing: { bg: "#2563eb", label: "Nearby Shop" },
};

// Remember Google Maps JS SDK auth/billing failure across tab switches in this session
let sessionMapsAuthFailed = false;

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function createPinDivIcon(color: string, rank: number | null, isSelected: boolean): L.DivIcon {
  const numbered = rank !== null && rank >= 1 && rank <= 10;
  const size = numbered ? 28 : 16;
  const selectedClass = isSelected ? " pf-pin-selected" : "";
  const label = numbered ? String(rank) : "";
  const fontSize = numbered ? "11px" : "0px";
  return L.divIcon({
    className: "pf-pin-icon",
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    popupAnchor: [0, -(size / 2 + 2)],
    html: `<div class="pf-pin-dot${selectedClass}" style="width:${size}px;height:${size}px;background-color:${color};font-size:${fontSize};">${label}</div>`,
  });
}

function createUserDivIcon(): L.DivIcon {
  return L.divIcon({
    className: "pf-pin-icon",
    iconSize: [18, 18],
    iconAnchor: [9, 9],
    html: `<div style="width:18px;height:18px;border-radius:9999px;background:#0f172a;border:3px solid #38bdf8;box-shadow:0 2px 8px rgba(15,23,42,0.45);"></div>`,
  });
}

export const GoogleMapPanel: React.FC<Props> = ({
  mapData,
  userLocation,
  selectedSupplierId,
  selectionNonce,
  onSelectMarker,
}) => {
  const googleContainerRef = useRef<HTMLDivElement | null>(null);
  const googleMapInstanceRef = useRef<any>(null);
  const googleMarkersRef = useRef<Map<string, any>>(new Map());
  const googleCircleRef = useRef<any>(null);

  const leafletContainerRef = useRef<HTMLDivElement | null>(null);
  const leafletMapRef = useRef<L.Map | null>(null);
  const circleLayerRef = useRef<L.Circle | null>(null);
  const userMarkerLayerRef = useRef<L.Marker | null>(null);
  const clusterGroupRef = useRef<MarkerClusterGroup | null>(null);
  const leafletMarkersRef = useRef<Map<string, { marker: L.Marker; color: string; rank: number | null }>>(new Map());

  const onSelectRef = useRef(onSelectMarker);
  onSelectRef.current = onSelectMarker;

  const [configChecked, setConfigChecked] = useState(false);
  const [mapsJsKey, setMapsJsKey] = useState<string>("");
  const [jsReady, setJsReady] = useState(false);
  const [mapsFailed, setMapsFailed] = useState<boolean>(sessionMapsAuthFailed);
  const [activeMarkerId, setActiveMarkerId] = useState<string | null>(null);
  const lastClickedOnMapRef = useRef<string | null>(null);
  const prevSyncKeyRef = useRef<string | null>(null);

  const markers = useMemo(() => mapData?.markers || [], [mapData]);
  const center = mapData?.center || userLocation;
  const radiusKm = mapData?.radius_km || 5;

  // Reset internal active pin when search results or center coordinates change
  useEffect(() => {
    setActiveMarkerId(null);
  }, [mapData, userLocation.lat, userLocation.lng]);

  // Check maps config once
  useEffect(() => {
    let active = true;
    apiFetch<{ maps_js_api_key: string; google_maps_js_enabled: boolean }>("/api/v1/maps/config")
      .then((cfg) => {
        if (!active) return;
        if (cfg.google_maps_js_enabled && cfg.maps_js_api_key && !sessionMapsAuthFailed) {
          setMapsJsKey(cfg.maps_js_api_key);
        } else {
          setMapsFailed(true);
        }
        setConfigChecked(true);
      })
      .catch(() => {
        if (!active) return;
        setMapsFailed(true);
        setConfigChecked(true);
      });
    return () => {
      active = false;
    };
  }, []);

  // Load Google Maps SDK only if a key is configured and hasn't failed
  useEffect(() => {
    if (!configChecked || !mapsJsKey || mapsFailed || sessionMapsAuthFailed) return;
    const markFailed = () => {
      sessionMapsAuthFailed = true;
      setMapsFailed(true);
      setJsReady(false);
    };
    window.gm_authFailure = markFailed;

    if (window.google?.maps) {
      setJsReady(true);
      return;
    }
    const id = "gmaps-js-sdk";
    const existing = document.getElementById(id) as HTMLScriptElement | null;
    if (existing) {
      const onReady = () => {
        if (!sessionMapsAuthFailed) setJsReady(true);
      };
      existing.addEventListener("load", onReady);
      existing.addEventListener("error", markFailed);
      return () => {
        existing.removeEventListener("load", onReady);
        existing.removeEventListener("error", markFailed);
      };
    }
    const s = document.createElement("script");
    s.id = id;
    s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(mapsJsKey)}`;
    s.async = true;
    s.onload = () => {
      if (!sessionMapsAuthFailed) setJsReady(true);
    };
    s.onerror = markFailed;
    document.head.appendChild(s);
  }, [configChecked, mapsJsKey, mapsFailed]);

  const useGoogleMap = Boolean(configChecked && mapsJsKey && jsReady && !mapsFailed && !sessionMapsAuthFailed);
  const useLeafletMap = Boolean(configChecked && (!mapsJsKey || mapsFailed || sessionMapsAuthFailed));

  const fitBoundsLeaflet = useCallback(() => {
    const map = leafletMapRef.current;
    if (!map) return;
    const bounds = L.latLngBounds([[center.lat, center.lng]]);
    if (markers.length > 0) {
      markers.forEach((m) => bounds.extend([m.position.lat, m.position.lng]));
    } else if (circleLayerRef.current) {
      bounds.extend(circleLayerRef.current.getBounds());
    }
    map.fitBounds(bounds, { padding: [32, 32], maxZoom: 15, animate: true });
  }, [center.lat, center.lng, markers]);

  const fitBoundsGoogle = useCallback(() => {
    const gmap = googleMapInstanceRef.current;
    if (!gmap || !window.google?.maps) return;
    const bounds = new window.google.maps.LatLngBounds();
    bounds.extend(center);
    if (markers.length > 0) {
      markers.forEach((m) => bounds.extend(m.position));
      gmap.fitBounds(bounds, 40);
    } else if (googleCircleRef.current) {
      const cb = googleCircleRef.current.getBounds();
      if (cb) gmap.fitBounds(cb, 20);
    }
  }, [center, markers]);

  const handleFitToResults = () => {
    if (useGoogleMap) fitBoundsGoogle();
    else fitBoundsLeaflet();
  };

  // ---- Google Maps lifecycle (only when useGoogleMap is true) ----
  useEffect(() => {
    if (!useGoogleMap || !googleContainerRef.current || !window.google?.maps) return;
    const container = googleContainerRef.current;
    const markFailed = () => {
      sessionMapsAuthFailed = true;
      setMapsFailed(true);
      setJsReady(false);
    };
    window.gm_authFailure = markFailed;

    const observer = new MutationObserver(() => {
      if (container.querySelector(".gm-err-container")) markFailed();
    });
    observer.observe(container, { childList: true, subtree: true });

    let tilesLoaded = false;
    const gmap = new window.google.maps.Map(container, {
      center,
      zoom: mapData?.zoom || 13,
      mapTypeControl: false,
      streetViewControl: false,
    });
    googleMapInstanceRef.current = gmap;
    googleMarkersRef.current.clear();

    window.google.maps.event.addListenerOnce(gmap, "tilesloaded", () => {
      tilesLoaded = true;
      if (container.querySelector(".gm-err-container")) markFailed();
    });
    const fallbackTimer = window.setTimeout(() => {
      if (!tilesLoaded || container.querySelector(".gm-err-container")) markFailed();
    }, 3500);

    new window.google.maps.Marker({
      position: center,
      map: gmap,
      title: "Your Location",
      icon: {
        path: window.google.maps.SymbolPath.CIRCLE,
        scale: 8,
        fillColor: "#0f172a",
        fillOpacity: 1,
        strokeColor: "#38bdf8",
        strokeWeight: 2,
      },
    });

    googleCircleRef.current = new window.google.maps.Circle({
      map: gmap,
      center,
      radius: radiusKm * 1000,
      fillColor: "#2563eb",
      fillOpacity: 0.06,
      strokeColor: "#2563eb",
      strokeWeight: 1.5,
    });

    const bounds = new window.google.maps.LatLngBounds();
    bounds.extend(center);

    markers.forEach((m, idx) => {
      const rank = m.rank ?? idx + 1;
      const showNumber = rank >= 1 && rank <= 10;
      const color = (PIN_COLORS[m.pin_type] || PIN_COLORS.maps_listing).bg;
      const mid = m.supplier_id || m.id || String(idx);
      const marker = new window.google.maps.Marker({
        position: m.position,
        map: gmap,
        title: m.title,
        label: showNumber ? { text: String(rank), color: "#ffffff", fontSize: "11px", fontWeight: "bold" } : undefined,
        icon: {
          path: window.google.maps.SymbolPath.CIRCLE,
          scale: showNumber ? 12 : 7,
          fillColor: color,
          fillOpacity: 0.95,
          strokeColor: "#ffffff",
          strokeWeight: 2,
        },
      });
      marker.addListener("click", () => {
        lastClickedOnMapRef.current = mid;
        setActiveMarkerId(mid);
        if (m.supplier_id && onSelectRef.current) onSelectRef.current(m.supplier_id);
      });
      googleMarkersRef.current.set(mid, marker);
      bounds.extend(m.position);
    });

    if (markers.length > 0) {
      gmap.fitBounds(bounds, 40);
    }

    return () => {
      window.clearTimeout(fallbackTimer);
      observer.disconnect();
      googleMapInstanceRef.current = null;
      googleMarkersRef.current.clear();
      googleCircleRef.current = null;
    };
  }, [useGoogleMap, mapData, center.lat, center.lng, radiusKm, markers]);

  // Sync list -> Google Map selection
  useEffect(() => {
    if (!useGoogleMap || !selectedSupplierId) return;
    const gmap = googleMapInstanceRef.current;
    const marker = googleMarkersRef.current.get(selectedSupplierId);
    if (gmap && marker) {
      setActiveMarkerId(selectedSupplierId);
      if (lastClickedOnMapRef.current === selectedSupplierId) {
        lastClickedOnMapRef.current = null;
        return;
      }
      gmap.panTo(marker.getPosition());
    }
  }, [useGoogleMap, selectedSupplierId]);

  // ---- Leaflet + OSM lifecycle (only when useLeafletMap is true) ----
  useEffect(() => {
    if (!useLeafletMap || !leafletContainerRef.current) return;
    if (leafletMapRef.current) return;

    const map = L.map(leafletContainerRef.current, {
      center: [center.lat, center.lng],
      zoom: mapData?.zoom || 13,
      zoomControl: true,
      scrollWheelZoom: true,
    });

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      maxZoom: 19,
    }).addTo(map);

    const clusterGroup = new MarkerClusterGroup({
      maxClusterRadius: 42,
      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
      zoomToBoundsOnClick: true,
      iconCreateFunction: (cluster) => {
        const count = cluster.getChildCount();
        const sizeClass = count >= 10 ? " pf-cluster-lg" : "";
        const size = count >= 10 ? 42 : 36;
        return L.divIcon({
          html: `<div class="pf-cluster-badge${sizeClass}">${count}</div>`,
          className: "pf-cluster-icon",
          iconSize: L.point(size, size),
        });
      },
    });
    map.addLayer(clusterGroup as unknown as L.Layer);

    leafletMapRef.current = map;
    clusterGroupRef.current = clusterGroup;

    return () => {
      leafletMarkersRef.current.clear();
      clusterGroupRef.current?.clearLayers();
      clusterGroupRef.current = null;
      circleLayerRef.current = null;
      userMarkerLayerRef.current = null;
      map.remove();
      leafletMapRef.current = null;
    };
  }, [useLeafletMap]);

  // Update Leaflet circle, user location, and markers when mapData / center changes
  useEffect(() => {
    const map = leafletMapRef.current;
    const clusterGroup = clusterGroupRef.current;
    if (!useLeafletMap || !map || !clusterGroup) return;

    // Update true geographic circle
    if (circleLayerRef.current) {
      circleLayerRef.current.remove();
    }
    const circle = L.circle([center.lat, center.lng], {
      radius: radiusKm * 1000,
      color: "#2563eb",
      weight: 1.5,
      opacity: 0.75,
      fillColor: "#3b82f6",
      fillOpacity: 0.08,
    }).addTo(map);
    circleLayerRef.current = circle;

    // Update user marker
    if (userMarkerLayerRef.current) {
      userMarkerLayerRef.current.remove();
    }
    const userMarker = L.marker([center.lat, center.lng], {
      icon: createUserDivIcon(),
      zIndexOffset: 500,
    })
      .bindTooltip(`Your Location (${center.lat.toFixed(3)}, ${center.lng.toFixed(3)})`, {
        direction: "top",
      })
      .addTo(map);
    userMarkerLayerRef.current = userMarker;

    // Rebuild markers inside cluster group
    clusterGroup.clearLayers();
    leafletMarkersRef.current.clear();

    const currentSelected = activeMarkerId || selectedSupplierId || null;
    const created: L.Marker[] = [];

    markers.forEach((m, idx) => {
      const rank = m.rank ?? idx + 1;
      const showRank = rank >= 1 && rank <= 10 ? rank : null;
      const color = (PIN_COLORS[m.pin_type] || PIN_COLORS.maps_listing).bg;
      const mid = m.supplier_id || m.id || String(idx);
      const isSelected = currentSelected === mid;

      const marker = L.marker([m.position.lat, m.position.lng], {
        icon: createPinDivIcon(color, showRank, isSelected),
        zIndexOffset: isSelected ? 1000 : showRank ? 100 - showRank : 0,
      });

      const distLabel = `${(m.distance_m / 1000).toFixed(1)} km`;
      const popupHtml = `<div style="min-width:160px;font-size:12px;">
        <div style="font-weight:700;color:#0f172a;">${showRank ? `#${showRank} ` : ""}${escapeHtml(m.title)}</div>
        <div style="color:#475569;margin-top:2px;">${distLabel}${m.address ? ` · ${escapeHtml(m.address)}` : ""}</div>
      </div>`;
      marker.bindPopup(popupHtml, { closeButton: false, offset: [0, -6] });

      marker.on("click", () => {
        lastClickedOnMapRef.current = mid;
        setActiveMarkerId(mid);
        if (m.supplier_id && onSelectRef.current) {
          onSelectRef.current(m.supplier_id);
        }
      });

      leafletMarkersRef.current.set(mid, { marker, color, rank: showRank });
      created.push(marker);
    });

    if (created.length > 0) {
      clusterGroup.addLayers(created);
    }

    // Fit map cleanly to results
    const bounds = L.latLngBounds([[center.lat, center.lng]]);
    if (markers.length > 0) {
      markers.forEach((m) => bounds.extend([m.position.lat, m.position.lng]));
      map.fitBounds(bounds, { padding: [32, 32], maxZoom: 15, animate: false });
    } else {
      map.fitBounds(circle.getBounds(), { padding: [20, 20], animate: false });
    }
  }, [useLeafletMap, mapData, center.lat, center.lng, radiusKm, markers]);

  // Sync selection -> Leaflet pin highlight & pan/spiderfy
  useEffect(() => {
    const map = leafletMapRef.current;
    const clusterGroup = clusterGroupRef.current;
    if (!useLeafletMap || !map || !clusterGroup) return;

    const currentSelected = selectedSupplierId || activeMarkerId || null;
    leafletMarkersRef.current.forEach(({ marker, color, rank }, mid) => {
      const isSel = mid === currentSelected;
      marker.setIcon(createPinDivIcon(color, rank, isSel));
      marker.setZIndexOffset(isSel ? 1000 : rank ? 100 - rank : 0);
    });

    const syncKey = selectedSupplierId ? `${selectedSupplierId}:${selectionNonce ?? 0}` : null;
    if (selectedSupplierId && syncKey !== prevSyncKeyRef.current) {
      prevSyncKeyRef.current = syncKey;
      const entry = leafletMarkersRef.current.get(selectedSupplierId);
      if (entry) {
        if (lastClickedOnMapRef.current === selectedSupplierId) {
          lastClickedOnMapRef.current = null;
          entry.marker.openPopup();
        } else {
          clusterGroup.zoomToShowLayer(entry.marker, () => {
            map.panTo(entry.marker.getLatLng(), { animate: true });
            entry.marker.openPopup();
          });
        }
      }
    } else if (!selectedSupplierId) {
      prevSyncKeyRef.current = null;
    }
  }, [useLeafletMap, selectedSupplierId, selectionNonce, activeMarkerId]);

  const activeId = activeMarkerId || selectedSupplierId || null;
  const selected: MapMarker | null =
    markers.find((m) => (m.supplier_id || m.id) === activeId) || markers[0] || null;

  return (
    <div className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50 px-4 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <Compass className="h-4 w-4 text-blue-600 shrink-0" />
          <span className="text-sm font-semibold text-slate-900 truncate">
            Shops Map ({radiusKm} km)
          </span>
          <span className="rounded-full bg-blue-50 border border-blue-200/60 px-2 py-0.5 text-[11px] font-semibold text-blue-700 tabular-nums">
            {markers.length}
          </span>
        </div>

        <button
          type="button"
          onClick={handleFitToResults}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 transition"
          title="Fit map view to all results"
        >
          <Maximize2 className="h-3 w-3 text-blue-600" /> Fit to results
        </button>
      </div>

      {/* Only one map canvas ever mounts at once (never Google + Leaflet simultaneously) */}
      {useGoogleMap ? (
        <div key="google-maps-canvas" ref={googleContainerRef} className="h-[380px] sm:h-[420px] w-full bg-slate-100" />
      ) : useLeafletMap ? (
        <div key="leaflet-osm-canvas" ref={leafletContainerRef} className="h-[380px] sm:h-[420px] w-full bg-slate-100" />
      ) : (
        <div key="map-loading-skeleton" className="h-[380px] sm:h-[420px] w-full bg-slate-100 animate-pulse flex items-center justify-center">
          <span className="text-xs font-medium text-slate-400">Loading interactive map...</span>
        </div>
      )}

      {/* Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 bg-white px-4 py-2 text-[11px] text-slate-600">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" /> In Stock
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-600" /> Similar
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-blue-600" /> Nearby
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-slate-900 ring-2 ring-sky-400" /> You
          </span>
        </div>
        <span className="text-[10px] text-slate-400">Top 10 numbered · pins clustered</span>
      </div>

      {selected && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 bg-slate-50/80 px-4 py-2.5 text-xs">
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <MapPin className="h-4 w-4 shrink-0 text-blue-600" />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold text-slate-900 truncate">{selected.title}</span>
                <VerifiedBadge verified={selected.verified_supplier} badge={selected.verification_badge} compact />
              </div>
              <div className="text-[11px] text-slate-500 truncate">
                {(selected.distance_m / 1000).toFixed(1)} km away
                {selected.travel_time_s ? ` · ~${Math.max(1, Math.round(selected.travel_time_s / 60))} min` : ""}
                {selected.address ? ` · ${selected.address}` : ""}
              </div>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {selected.directions_url && (
              <a
                href={selected.directions_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 font-medium text-white hover:bg-blue-700"
              >
                <Navigation className="h-3.5 w-3.5" /> Directions
              </a>
            )}
            {selected.maps_url && (
              <a
                href={selected.maps_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
              >
                <ExternalLink className="h-3.5 w-3.5" /> Maps
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
