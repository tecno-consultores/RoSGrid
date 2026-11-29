<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
  import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue';
  import { getActivePinia } from 'pinia';
  import L from 'leaflet';
  import type { RouterItem } from '@/types';
  import { escapeHtml, sanitizeHtml } from '@/utils/security';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';

  const { t, locale } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  interface LocationGroup {
    lat: number;
    lng: number;
    routers: RouterItem[];
  }

  const props = withDefaults(
    defineProps<{
      routers: RouterItem[];
      selectedRouterId?: string | null;
      enableCoordinatePicker?: boolean;
      centerCoordinates?: [number, number];
      zoomLevel?: number;
    }>(),
    {
      selectedRouterId: null,
      enableCoordinatePicker: false,
      centerCoordinates: () => [10.4806, -66.9036], // Caracas por defecto
      zoomLevel: 12,
    },
  );

  const emit = defineEmits<{
    (e: 'select-router', routerId: string): void;
    (e: 'open-webfig', routerId: string): void;
    (e: 'coordinates-selected', coords: { lat: number; lng: number }): void;
  }>();

  const isHeadlessTest = computed(() => {
    if (import.meta.env.VITE_FORCE_MOCK_MAP === 'true') {
      return true;
    }
    if (typeof window !== 'undefined') {
      return new URLSearchParams(window.location.search).get('mockMap') === '1';
    }
    return false;
  });

  function getTenantHqCoords(): [number, number] {
    try {
      const pinia = getActivePinia();
      if (pinia) {
        return useAuthStore(pinia).tenantHqCoordinates;
      }
    } catch {
      // Fallback
    }
    return [10.4806, -66.9036];
  }

  const mapContainer = ref<HTMLDivElement | null>(null);
  let mapInstance: L.Map | null = null;
  let markersLayer: L.LayerGroup | null = null;
  let spiderLayer: L.LayerGroup | null = null;
  let resizeObserver: ResizeObserver | null = null;
  let hasInitialAutoCentered = false;
  let lastSelfSelectedRouterId: string | null = null;

  function getStatusColor(router: RouterItem): string {
    if (router.admin_state === 'MAINTENANCE') return '#38BDF8';
    if (!router.is_reachable || router.ssl_trust_status === 'FINGERPRINT_MISMATCH') {
      return '#EF4444';
    }
    return '#22C55E';
  }

  function getGroupStatusColor(routers: RouterItem[]): string {
    if (routers.some((r) => !r.is_reachable || r.ssl_trust_status === 'FINGERPRINT_MISMATCH')) {
      return '#EF4444';
    }
    if (routers.some((r) => r.admin_state === 'MAINTENANCE')) {
      return '#38BDF8';
    }
    return '#22C55E';
  }

  function createRouterIcon(color: string, label: string): L.DivIcon {
    const ariaLabel = escapeHtml(t('inventory.osm_map.pin_single_aria', { name: label }));
    return L.divIcon({
      className: 'rg-map-pin-container',
      html: `
        <div class="rg-map-pin" style="--pin-color: ${color};" role="button" tabindex="0" aria-label="${ariaLabel}">
          <div class="pin-pulse"></div>
          <div class="pin-dot"></div>
        </div>
      `,
      iconSize: [24, 24],
      iconAnchor: [12, 12],
    });
  }

  function createMultiRouterIcon(color: string, routers: RouterItem[]): L.DivIcon {
    const count = routers.length;
    const names = routers.map((r) => r.display_name).join(', ');
    const ariaLabel = escapeHtml(t('inventory.osm_map.pin_multi_aria', { count, names }));
    return L.divIcon({
      className: 'rg-map-pin-container',
      html: `
        <div class="rg-map-pin rg-map-pin--multi" style="--pin-color: ${color};" role="button" tabindex="0" aria-label="${ariaLabel}">
          <div class="pin-pulse pin-pulse--multi"></div>
          <div class="pin-dot pin-dot--multi">
            <span class="pin-count-badge">${count}</span>
          </div>
        </div>
      `,
      iconSize: [28, 28],
      iconAnchor: [14, 14],
    });
  }

  function createSingleRouterPopup(r: RouterItem): HTMLElement {
    const popupContent = document.createElement('div');
    popupContent.className = 'rg-map-popup';
    const displayName = escapeHtml(r.display_name);
    const rosIdentity = escapeHtml(r.ros_identity || r.display_name);
    const networkRole = escapeHtml(r.network_role || 'GENERAL');
    const ipAddress = escapeHtml(r.ip_address);
    const rosVersion = escapeHtml(r.ros_version || '7.x');
    const routerId = escapeHtml(r.id);

    popupContent.innerHTML = sanitizeHtml(`
      <div class="popup-title"><strong>${displayName}</strong></div>
      <div class="popup-identity">${escapeHtml(t('inventory.osm_map.popup_identity'))} <code>${rosIdentity}</code></div>
      <div class="popup-role">${escapeHtml(t('inventory.osm_map.popup_role'))} <span class="badge-role">${networkRole}</span></div>
      <div class="popup-meta">IP: <code>${ipAddress}</code> | v${rosVersion}</div>
      <div class="popup-actions">
        <button type="button" class="btn-popup-webfig" data-router-id="${routerId}">
          ${escapeHtml(t('inventory.osm_map.popup_open_webfig'))}
        </button>
      </div>
    `);

    L.DomEvent.disableClickPropagation(popupContent);
    const webfigBtn = popupContent.querySelector('.btn-popup-webfig') as HTMLButtonElement | null;
    if (webfigBtn) {
      L.DomEvent.disableClickPropagation(webfigBtn);
      L.DomEvent.on(webfigBtn, 'click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        L.DomEvent.preventDefault(ev);
        emit('open-webfig', r.id);
      });
    }

    return popupContent;
  }

  function createMultiRouterPopup(grp: LocationGroup): HTMLElement {
    const popupContent = document.createElement('div');
    popupContent.className = 'rg-map-popup rg-map-popup--multi';

    const itemsHtml = grp.routers
      .map((r) => {
        const color = getStatusColor(r);
        let stateText = t('inventory.osm_map.state_operational');
        if (!r.is_reachable) {
          stateText = t('inventory.osm_map.state_offline');
        } else if (r.admin_state === 'MAINTENANCE') {
          stateText = t('inventory.osm_map.state_maintenance');
        }
        const displayName = escapeHtml(r.display_name);
        const rosIdentity = escapeHtml(r.ros_identity || r.display_name);
        const networkRole = escapeHtml(r.network_role || 'GENERAL');
        const ipAddress = escapeHtml(r.ip_address);
        const rosVersion = escapeHtml(r.ros_version || '7.x');
        const routerId = escapeHtml(r.id);

        return `
          <div class="popup-router-item" data-router-id="${routerId}">
            <div class="router-item-header">
              <span class="status-indicator" style="background-color: ${color};" title="${escapeHtml(stateText)}"></span>
              <strong class="router-item-name" title="${displayName}">${displayName}</strong>
              <span class="badge-role">${networkRole}</span>
            </div>
            <div class="router-item-details">
              <div>${escapeHtml(t('inventory.osm_map.popup_identity'))} <code>${rosIdentity}</code></div>
              <div>IP: <code>${ipAddress}</code> | v${rosVersion}</div>
            </div>
            <div class="router-item-actions">
              <button type="button" class="btn-popup-select" data-router-id="${routerId}">
                ${escapeHtml(t('inventory.osm_map.popup_select'))}
              </button>
              <button type="button" class="btn-popup-webfig" data-router-id="${routerId}">
                ${escapeHtml(t('inventory.osm_map.popup_webfig_short'))}
              </button>
            </div>
          </div>
        `;
      })
      .join('');

    popupContent.innerHTML = sanitizeHtml(`
      <div class="popup-site-header">
        <div class="site-badge">${escapeHtml(t('inventory.osm_map.shared_site_badge'))}</div>
        <div class="site-title">${escapeHtml(t('inventory.osm_map.shared_site_title', { count: grp.routers.length }))}</div>
        <div class="site-coords"><code>${Number(grp.lat).toFixed(5)}, ${Number(grp.lng).toFixed(5)}</code></div>
      </div>
      <div class="popup-routers-list">
        ${itemsHtml}
      </div>
    `);

    L.DomEvent.disableClickPropagation(popupContent);
    const webfigBtns = popupContent.querySelectorAll<HTMLButtonElement>('.btn-popup-webfig');
    webfigBtns.forEach((btn) => {
      L.DomEvent.disableClickPropagation(btn);
      L.DomEvent.on(btn, 'click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        L.DomEvent.preventDefault(ev);
        const rId = btn.dataset.routerId;
        if (rId) emit('open-webfig', rId);
      });
    });

    const selectBtns = popupContent.querySelectorAll<HTMLButtonElement>('.btn-popup-select');
    selectBtns.forEach((btn) => {
      L.DomEvent.disableClickPropagation(btn);
      L.DomEvent.on(btn, 'click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        L.DomEvent.preventDefault(ev);
        const rId = btn.dataset.routerId;
        if (rId) emit('select-router', rId);
      });
    });

    return popupContent;
  }

  function getSpiderfiedPositions(center: L.LatLng, count: number): L.LatLng[] {
    if (!mapInstance) return new Array(count).fill(center);
    if (count <= 1) return [center];

    const centerPoint = mapInstance.latLngToLayerPoint(center);
    // Radio en píxeles ajustado dinámicamente según cantidad de equipos (36px a 56px)
    const radius = Math.min(56, 36 + count * 4);
    const positions: L.LatLng[] = [];

    const angleStep = (2 * Math.PI) / count;
    const startAngle = -Math.PI / 2; // Inicia arriba a las 12:00

    for (let i = 0; i < count; i++) {
      const angle = startAngle + i * angleStep;
      const pt = L.point(
        centerPoint.x + radius * Math.cos(angle),
        centerPoint.y + radius * Math.sin(angle),
      );
      positions.push(mapInstance.layerPointToLatLng(pt));
    }

    return positions;
  }

  function spiderfyGroup(grp: LocationGroup) {
    if (!mapInstance || !spiderLayer) return;
    spiderLayer.clearLayers();

    const center = L.latLng(grp.lat, grp.lng);
    const count = grp.routers.length;
    const positions = getSpiderfiedPositions(center, count);

    for (let i = 0; i < count; i++) {
      const r = grp.routers[i];
      const pos = positions[i];
      const color = getStatusColor(r);

      // Línea conectora gráfica (spider leg) desde el centro del sitio
      try {
        const leg = L.polyline([center, pos], {
          color: '#22d3ee',
          weight: 1.5,
          opacity: 0.7,
          dashArray: '3, 4',
        });
        spiderLayer.addLayer(leg);
      } catch {
        // Fallback seguro para entornos de prueba JSDOM sin renderizador vectorial SVG/Canvas
      }

      // Marcador individual separado radialmente
      const icon = createRouterIcon(color, r.display_name);
      const marker = L.marker(pos, { icon, keyboard: false });
      marker.bindPopup(createSingleRouterPopup(r));
      attachMarkerKeyboardSupport(marker, () => {
        lastSelfSelectedRouterId = r.id;
        emit('select-router', r.id);
      });
      spiderLayer.addLayer(marker);
    }
  }

  function attachMarkerKeyboardSupport(marker: L.Marker, onActivate: () => void): void {
    marker.on('click', onActivate);
    marker.on('add', () => {
      const rootEl = typeof marker.getElement === 'function' ? marker.getElement() : undefined;
      if (!rootEl) return;
      const targetEl = (rootEl.querySelector('[role="button"]') as HTMLElement | null) || rootEl;
      if (targetEl.dataset.keyboardBound === 'true') return;
      targetEl.dataset.keyboardBound = 'true';
      targetEl.addEventListener('keydown', (ev: KeyboardEvent) => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          ev.stopPropagation();
          onActivate();
        }
      });
    });
  }

  function clearSpiderLayer() {
    if (spiderLayer) {
      spiderLayer.clearLayers();
    }
  }

  function getDistanceMeters(lat1: number, lon1: number, lat2: number, lon2: number): number {
    const R = 6371000;
    const dLat = ((lat2 - lat1) * Math.PI) / 180;
    const dLon = ((lon2 - lon1) * Math.PI) / 180;
    const a =
      Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos((lat1 * Math.PI) / 180) *
        Math.cos((lat2 * Math.PI) / 180) *
        Math.sin(dLon / 2) *
        Math.sin(dLon / 2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    return R * c;
  }

  function buildLocationGroups(routers: RouterItem[]): LocationGroup[] {
    const groups: LocationGroup[] = [];
    for (const r of routers) {
      if (
        r.latitude !== undefined &&
        r.latitude !== null &&
        (r.latitude as unknown) !== '' &&
        r.longitude !== undefined &&
        r.longitude !== null &&
        (r.longitude as unknown) !== ''
      ) {
        const lat = Number(r.latitude);
        const lng = Number(r.longitude);
        if (!Number.isNaN(lat) && !Number.isNaN(lng)) {
          const match = groups.find((g) => getDistanceMeters(g.lat, g.lng, lat, lng) <= 25);
          if (match) {
            match.routers.push(r);
          } else {
            groups.push({ lat, lng, routers: [r] });
          }
        }
      }
    }
    return groups;
  }

  function renderGroupMarker(grp: LocationGroup): void {
    if (!markersLayer) return;

    if (grp.routers.length === 1) {
      const r = grp.routers[0];
      const color = getStatusColor(r);
      const icon = createRouterIcon(color, r.display_name);
      const marker = L.marker([grp.lat, grp.lng], { icon, keyboard: false });

      marker.bindPopup(createSingleRouterPopup(r));
      attachMarkerKeyboardSupport(marker, () => {
        clearSpiderLayer();
        lastSelfSelectedRouterId = r.id;
        emit('select-router', r.id);
      });

      markersLayer.addLayer(marker);
    } else {
      const groupColor = getGroupStatusColor(grp.routers);
      const icon = createMultiRouterIcon(groupColor, grp.routers);
      const clusterMarker = L.marker([grp.lat, grp.lng], { icon, keyboard: false });

      clusterMarker.bindPopup(createMultiRouterPopup(grp));
      attachMarkerKeyboardSupport(clusterMarker, () => {
        if (grp.routers.length > 0) {
          lastSelfSelectedRouterId = grp.routers[0].id;
          emit('select-router', grp.routers[0].id);
        }
        spiderfyGroup(grp);
      });

      markersLayer.addLayer(clusterMarker);
    }
  }

  function applyInitialMapView(groups: LocationGroup[]): void {
    if (!mapInstance || hasInitialAutoCentered) return;
    // Auto-encuadre inicial sobre los nodos reales del tenant (1 o múltiples sitios)
    try {
      if (groups.length === 0) {
        mapInstance.setView(getTenantHqCoords(), props.zoomLevel);
      } else if (groups.length === 1) {
        mapInstance.setView([groups[0].lat, groups[0].lng], Math.max(props.zoomLevel, 14));
        hasInitialAutoCentered = true;
      } else {
        mapInstance.invalidateSize({ animate: false, pan: false });
        const bounds = L.latLngBounds(groups.map((g) => [g.lat, g.lng]));
        mapInstance.fitBounds(bounds, { padding: [50, 50], maxZoom: 15, animate: false });
        hasInitialAutoCentered = true;
      }
    } catch {
      // Ignorar en entornos sin motor de renderizado vectorial
    }
  }

  function renderMarkers() {
    if (!mapInstance || !markersLayer) return;
    markersLayer.clearLayers();
    clearSpiderLayer();

    const groups = buildLocationGroups(props.routers);
    for (const grp of groups) {
      renderGroupMarker(grp);
    }

    applyInitialMapView(groups);
  }

  function initMap() {
    if (!mapContainer.value) return;
    hasInitialAutoCentered = false;
    lastSelfSelectedRouterId = null;

    const initialCenter =
      props.centerCoordinates &&
      (props.centerCoordinates[0] !== 10.4806 || props.centerCoordinates[1] !== -66.9036)
        ? props.centerCoordinates
        : getTenantHqCoords();

    mapInstance = L.map(mapContainer.value, {
      center: initialCenter,
      zoom: props.zoomLevel,
      zoomControl: true,
      attributionControl: true,
    });

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> contributors',
    }).addTo(mapInstance);

    markersLayer = L.layerGroup().addTo(mapInstance);
    spiderLayer = L.layerGroup().addTo(mapInstance);
    renderMarkers();

    // Limpiar spiderfy al hacer zoom para recalcular posiciones
    mapInstance.on('zoomstart', clearSpiderLayer);

    // Asegurar que el popup abierto no propague clics al mapa base (los listeners se atan al construir el popup)
    mapInstance.on('popupopen', (e: L.PopupEvent) => {
      const popupEl = e.popup.getElement();
      if (!popupEl) return;
      L.DomEvent.disableClickPropagation(popupEl);
    });

    // Modo selector de coordenadas
    mapInstance.on('click', (e: L.LeafletMouseEvent) => {
      clearSpiderLayer();
      if (props.enableCoordinatePicker) {
        emit('coordinates-selected', { lat: e.latlng.lat, lng: e.latlng.lng });
      }
    });
  }

  watch(
    () => props.routers,
    () => {
      renderMarkers();
    },
    { deep: true },
  );

  watch(locale, () => {
    renderMarkers();
  });

  watch(
    () => props.selectedRouterId,
    (id) => {
      if (!id || !mapInstance) return;
      if (lastSelfSelectedRouterId === id) {
        lastSelfSelectedRouterId = null;
        return;
      }
      lastSelfSelectedRouterId = null;
      const target = props.routers.find((r) => r.id === id);
      if (target && target.latitude != null && target.longitude != null) {
        mapInstance.flyTo([target.latitude, target.longitude], 15, { duration: 1 });
      }
    },
  );

  watch(
    () => {
      try {
        const pinia = getActivePinia();
        return pinia ? useAuthStore(pinia).tenantHqCoordinates : null;
      } catch {
        return null;
      }
    },
    (newHq) => {
      if (!mapInstance || isHeadlessTest.value || !newHq) return;
      if (props.routers.length === 0) {
        try {
          mapInstance.setView(newHq, props.zoomLevel);
        } catch {
          // Ignorar en entorno JSDOM
        }
      }
    },
    { deep: true },
  );

  onMounted(() => {
    if (isHeadlessTest.value) return;
    initMap();
    if (typeof ResizeObserver !== 'undefined' && mapContainer.value) {
      resizeObserver = new ResizeObserver(() => {
        if (mapInstance) {
          mapInstance.invalidateSize({ animate: false, pan: false });
        }
      });
      resizeObserver.observe(mapContainer.value);
    }
    setManagedTimeout(() => {
      if (mapInstance) {
        mapInstance.invalidateSize({ animate: false, pan: false });
      }
    }, 150);
    setManagedTimeout(() => {
      if (mapInstance) {
        mapInstance.invalidateSize({ animate: false, pan: false });
      }
    }, 500);
  });

  onBeforeUnmount(() => {
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    clearSpiderLayer();
    if (markersLayer) {
      markersLayer.clearLayers();
      markersLayer = null;
    }
    if (spiderLayer) {
      spiderLayer.clearLayers();
      spiderLayer = null;
    }
    if (mapInstance) {
      mapInstance.remove();
      mapInstance = null;
    }
  });
</script>

<template>
  <div class="map-wrapper">
    <div
      v-if="isHeadlessTest"
      class="deterministic-grid-placeholder"
      :aria-label="t('inventory.osm_map.deterministic_aria')"
    >
      <div v-for="r in routers" :key="r.id" class="deterministic-pin">
        {{ r.display_name }} ({{ r.latitude }}, {{ r.longitude }})
      </div>
    </div>
    <div
      v-else
      ref="mapContainer"
      class="osm-map-container"
      :aria-label="t('inventory.osm_map.map_aria')"
    ></div>
  </div>
</template>

<style>
  /* Clases globales de Leaflet para estilizado táctico */
  .rg-map-pin-container {
    background: transparent;
    border: none;
  }

  .rg-map-pin {
    width: 20px;
    height: 20px;
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }

  .pin-dot {
    width: 12px;
    height: 12px;
    background-color: var(--pin-color, #22d3ee);
    border-radius: 50%;
    border: 2px solid #0b0f19;
    box-shadow: 0 0 8px var(--pin-color, #22d3ee);
    z-index: 2;
  }

  .pin-pulse {
    position: absolute;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    background-color: var(--pin-color, #22d3ee);
    opacity: 0.35;
    animation: pin-pulsate 2s infinite ease-out;
    pointer-events: none;
  }

  /* Pin para Múltiples Equipos en la Misma Ubicación (Co-ubicados) */
  .rg-map-pin--multi {
    width: 28px;
    height: 28px;
  }

  .pin-dot--multi {
    width: 22px;
    height: 22px;
    border-radius: 50%;
    background-color: var(--pin-color, #22d3ee);
    border: 2px solid #0b0f19;
    box-shadow: 0 0 10px var(--pin-color, #22d3ee);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 3;
  }

  .pin-count-badge {
    font-size: 11px;
    font-weight: 800;
    font-family: 'JetBrains Mono', monospace, sans-serif;
    color: #0b0f19;
    line-height: 1;
    user-select: none;
  }

  .pin-pulse--multi {
    width: 34px;
    height: 34px;
  }

  @keyframes pin-pulsate {
    0% {
      transform: scale(0.6);
      opacity: 0.6;
    }
    100% {
      transform: scale(1.6);
      opacity: 0;
    }
  }

  .leaflet-popup .leaflet-popup-content-wrapper {
    background: #111827;
    color: #f8fafc;
    border: 1px solid #1e293b;
    border-radius: 6px;
    box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.5);
  }

  .leaflet-popup .leaflet-popup-tip {
    background: #111827;
  }

  .rg-map-popup {
    font-size: 0.85rem;
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 180px;
  }

  .popup-title {
    font-size: 0.95rem;
    color: #22d3ee;
  }

  .popup-identity code,
  .popup-meta code {
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    color: #cbd5e1;
  }

  .btn-popup-webfig {
    margin-top: 6px;
    background: #22d3ee;
    color: #0b0f19;
    border: none;
    padding: 6px 12px;
    border-radius: 4px;
    font-weight: 700;
    font-size: 0.75rem;
    cursor: pointer;
    width: 100%;
    transition: opacity 0.15s ease;
  }

  .btn-popup-webfig:hover {
    opacity: 0.9;
  }

  /* Popup para Múltiples Equipos Co-ubicados */
  .rg-map-popup--multi {
    max-height: 360px;
    overflow-y: auto;
    width: 280px;
    gap: 8px;
    padding: 2px;
  }

  .popup-site-header {
    border-bottom: 1px solid #1e293b;
    padding-bottom: 6px;
    margin-bottom: 4px;
  }

  .site-badge {
    font-size: 0.68rem;
    font-weight: 700;
    color: #22d3ee;
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }

  .site-title {
    font-size: 0.88rem;
    font-weight: 700;
    color: #f8fafc;
  }

  .site-coords {
    font-size: 0.72rem;
    color: #94a3b8;
  }

  .popup-routers-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .popup-router-item {
    background: rgba(15, 23, 42, 0.6);
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    transition: border-color 0.15s ease;
  }

  .popup-router-item:hover {
    border-color: #334155;
    background: rgba(15, 23, 42, 0.85);
  }

  .router-item-header {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .router-item-header .status-indicator {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }

  .router-item-name {
    font-size: 0.82rem;
    color: #f8fafc;
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .badge-role {
    font-size: 0.65rem;
    background: #083344;
    color: #67e8f9;
    padding: 2px 6px;
    border-radius: 4px;
    font-weight: 600;
  }

  .router-item-details {
    font-size: 0.72rem;
    color: #cbd5e1;
    line-height: 1.3;
  }

  .router-item-details code {
    font-family: 'JetBrains Mono', monospace;
    color: #38bdf8;
  }

  .router-item-actions {
    display: flex;
    gap: 6px;
    margin-top: 4px;
  }

  .btn-popup-select {
    flex: 1;
    background: #1e293b;
    border: 1px solid #334155;
    color: #f1f5f9;
    padding: 4px 8px;
    border-radius: 4px;
    font-size: 0.72rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-popup-select:hover {
    background: #0e7490;
    border-color: #22d3ee;
    color: #ffffff;
  }

  /* Filtro de bajo encandilamiento para temas dark y noc-high-contrast */
  [data-theme='dark'] .leaflet-tile-pane,
  [data-theme='noc-high-contrast'] .leaflet-tile-pane {
    filter: brightness(0.82) contrast(1.15) saturate(0.8);
  }
</style>

<style scoped>
  .map-wrapper {
    width: 100%;
    height: 100%;
    min-height: 480px;
    position: relative;
    border-radius: 8px;
    overflow: hidden;
    border: 1px solid var(--rg-border-grid, #1e293b);
  }

  .osm-map-container {
    width: 100%;
    height: 100%;
    min-height: 480px;
  }

  .deterministic-grid-placeholder {
    width: 100%;
    height: 100%;
    position: absolute;
    inset: 0;
    z-index: 1000;
  }
</style>
