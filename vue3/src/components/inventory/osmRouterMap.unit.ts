/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import OsmRouterMap from './OsmRouterMap.vue';
import type { RouterItem } from '@/types';
import L from 'leaflet';

const sampleRouters: RouterItem[] = [
  {
    id: 'r-1',
    tenant_id: 't-1',
    display_name: 'CCR2004-Caracas',
    ros_identity: 'CCR-Core',
    ip_address: '10.0.0.1',
    api_port: 8728,
    ros_version: '7.18',
    admin_state: 'PRODUCTION',
    is_reachable: true,
    latitude: 10.4806,
    longitude: -66.9036,
    network_role: 'EDGE_BGP',
  },
  {
    id: 'r-2',
    tenant_id: 't-1',
    display_name: 'RB4011-Valencia',
    ip_address: '10.0.0.2',
    api_port: 8728,
    ros_version: '7.18',
    admin_state: 'MAINTENANCE',
    is_reachable: false,
    latitude: 10.162,
    longitude: -68.0077,
    network_role: 'TOWER_AP',
    ssl_trust_status: 'FINGERPRINT_MISMATCH',
  },
];

describe('OsmRouterMap.vue — Mapa Interactivo Leaflet & OpenStreetMap', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    Object.defineProperty(navigator, 'webdriver', {
      value: false,
      configurable: true,
    });
  });

  it('monta el contenedor de mapa accesible, reacciona a cambios de lista y click de marcadores/coordenadas', async () => {
    let capturedMap: L.Map | null = null;
    let capturedMarker: L.Marker | null = null;
    const origMap = L.map;
    const origMarker = L.marker;

    vi.spyOn(L, 'map').mockImplementation((el, opts) => {
      const instance = origMap(el, opts);
      capturedMap = instance;
      return instance;
    });

    vi.spyOn(L, 'marker').mockImplementation((coords, opts) => {
      const m = origMarker(coords, opts);
      if (!capturedMarker) capturedMarker = m;
      return m;
    });

    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
        enableCoordinatePicker: true,
      },
    });

    expect(wrapper.find('.osm-map-container').exists()).toBe(true);

    // Simular click en mapa para disparar selector de coordenadas
    if (capturedMap) {
      (capturedMap as L.Map).fire('click', { latlng: { lat: 10.48, lng: -66.9 } });
      expect(wrapper.emitted('coordinates-selected')).toBeTruthy();
    }

    // Simular click en marcador y en botón webfig del popup
    if (capturedMarker) {
      (capturedMarker as L.Marker).fire('click');
      expect(wrapper.emitted('select-router')).toBeTruthy();

      const popup = (capturedMarker as L.Marker).getPopup();
      if (popup) {
        const content = popup.getContent() as HTMLElement;
        const btn = content.querySelector('.btn-popup-webfig') as HTMLButtonElement;
        if (btn) {
          btn.click();
          expect(wrapper.emitted('open-webfig')).toHaveLength(1);
        }
      }
    }

    // Actualizar lista de routers para activar watcher con diferentes estados
    await wrapper.setProps({
      routers: [
        ...sampleRouters,
        {
          id: 'r-3',
          tenant_id: 't-1',
          display_name: 'Router-Degraded',
          ip_address: '10.0.0.3',
          api_port: 8728,
          ros_version: '7.18',
          admin_state: 'PRODUCTION',
          ssl_trust_status: 'FINGERPRINT_MISMATCH',
          is_reachable: true,
          latitude: 10.5,
          longitude: -66.9,
        },
        {
          id: 'r-4',
          tenant_id: 't-1',
          display_name: 'Router-Offline',
          ip_address: '10.0.0.4',
          api_port: 8728,
          ros_version: '7.18',
          admin_state: 'PRODUCTION',
          is_reachable: false,
          latitude: 10.6,
          longitude: -66.8,
        },
      ],
    });
  });

  it('renderiza vista determinista solo cuando ?mockMap=1 o VITE_FORCE_MOCK_MAP es explícito', () => {
    Object.defineProperty(navigator, 'webdriver', {
      value: true,
      configurable: true,
    });

    const realLeafletWrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
      },
    });
    expect(realLeafletWrapper.find('.osm-map-container').exists()).toBe(true);
    expect(realLeafletWrapper.find('.deterministic-grid-placeholder').exists()).toBe(false);
    realLeafletWrapper.unmount();

    const prevUrl = window.location.href;
    window.history.replaceState({}, '', '/inventory?mockMap=1');
    const mockWrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
      },
    });

    expect(mockWrapper.find('.deterministic-grid-placeholder').exists()).toBe(true);
    window.history.replaceState({}, '', prevUrl);
  });

  it('responde al cambio de selectedRouterId y coordenadas', async () => {
    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
        selectedRouterId: null,
      },
    });

    await wrapper.setProps({ selectedRouterId: 'r-1' });
    await wrapper.setProps({ selectedRouterId: 'non-existing' });
    await wrapper.setProps({ selectedRouterId: '' });
    await wrapper.setProps({
      routers: [
        {
          id: 'r-no-coords',
          tenant_id: 't-1',
          display_name: 'No-Coords',
          ip_address: '10.0.0.99',
          api_port: 8728,
          ros_version: '7.18',
          admin_state: 'PRODUCTION',
          is_reachable: true,
        },
      ],
      selectedRouterId: 'r-no-coords',
    });
    wrapper.unmount();
  });

  it('agrupa 2 o más routers en la misma ubicación, crea pin con badge y muestra todos los equipos en el popup', async () => {
    const createdMarkers: L.Marker[] = [];
    const origMarker = L.marker;

    vi.spyOn(L, 'marker').mockImplementation((coords, opts) => {
      const m = origMarker(coords, opts);
      createdMarkers.push(m);
      return m;
    });

    // 2 routers exactamente en las mismas coordenadas (Caracas)
    const coLocatedRouters: RouterItem[] = [
      {
        id: 'r-coloc-1',
        tenant_id: 't-1',
        display_name: 'Router-Rack-Principal',
        ros_identity: 'CCR-Rack1',
        ip_address: '10.10.10.1',
        api_port: 8728,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        latitude: 10.4806,
        longitude: -66.9036,
        network_role: 'EDGE_BGP',
      },
      {
        id: 'r-coloc-2',
        tenant_id: 't-1',
        display_name: 'Router-Rack-Secundario',
        ros_identity: 'RB-Rack2',
        ip_address: '10.10.10.2',
        api_port: 8728,
        ros_version: '7.18',
        admin_state: 'MAINTENANCE',
        is_reachable: true,
        latitude: 10.4806,
        longitude: -66.9036,
        network_role: 'CORE_AGGREGATION',
      },
    ];

    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: coLocatedRouters,
      },
    });

    expect(wrapper.find('.osm-map-container').exists()).toBe(true);
    expect(createdMarkers.length).toBe(1);

    const clusterMarker = createdMarkers[0];
    const popup = clusterMarker.getPopup();
    expect(popup).toBeDefined();

    if (popup) {
      const content = popup.getContent() as HTMLElement;
      expect(content.textContent).toContain('2 Routers en la misma ubicación');
      expect(content.textContent).toContain('Router-Rack-Principal');
      expect(content.textContent).toContain('Router-Rack-Secundario');
      expect(content.textContent).toContain('10.10.10.1');
      expect(content.textContent).toContain('10.10.10.2');

      // Ambos botones de WebFig deben estar presentes
      const webfigBtns = content.querySelectorAll('.btn-popup-webfig');
      expect(webfigBtns.length).toBe(2);

      // Ambos botones de selección deben estar presentes
      const selectBtns = content.querySelectorAll('.btn-popup-select');
      expect(selectBtns.length).toBe(2);
    }

    // Al hacer clic en el cluster, se emite selección y se despliegan los marcadores radiales (spiderfy)
    clusterMarker.fire('click');
    expect(wrapper.emitted('select-router')).toBeTruthy();
    expect(createdMarkers.length).toBe(3); // 1 cluster + 2 radial spider markers
  });

  it('centra el mapa con setView cuando existe un único router o grupo en la flota (groups.length === 1)', async () => {
    let capturedMap: L.Map | null = null;
    const origMap = L.map;

    vi.spyOn(L, 'map').mockImplementation((el, opts) => {
      const instance = origMap(el, opts);
      vi.spyOn(instance, 'setView');
      capturedMap = instance;
      return instance;
    });

    const singleSiteRouters: RouterItem[] = [
      {
        id: 'r-single-site',
        tenant_id: 't-1',
        display_name: 'CCR2004-SingleSite',
        ros_identity: 'CCR-Single',
        ip_address: '10.20.30.1',
        api_port: 8728,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        latitude: 10.2323,
        longitude: -67.8798,
        network_role: 'EDGE_BGP',
      },
    ];

    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: singleSiteRouters,
      },
    });

    expect(wrapper.find('.osm-map-container').exists()).toBe(true);
    expect(capturedMap).not.toBeNull();
    if (capturedMap) {
      expect((capturedMap as L.Map).setView).toHaveBeenCalledWith(
        [10.2323, -67.8798],
        expect.any(Number),
      );
    }
  });

  it('activa marcador con Enter y Space (preventDefault) mediante teclado', async () => {
    const singleRouter: RouterItem = {
      id: 'r-kbd-osm',
      tenant_id: 't-1',
      display_name: 'CCR-Keyboard-OSM',
      ip_address: '10.10.20.1',
      api_port: 8728,
      ros_version: '7.16',
      admin_state: 'PRODUCTION',
      is_reachable: true,
      latitude: 10.48,
      longitude: -66.9,
    };

    const wrapper = mount(OsmRouterMap, {
      props: { routers: [singleRouter] },
    });
    await wrapper.vm.$nextTick();

    const btnEl = wrapper.find('.rg-map-pin[role="button"]');
    expect(btnEl.exists()).toBe(true);
    expect(btnEl.attributes('tabindex')).toBe('0');

    await btnEl.trigger('keydown', { key: 'Enter' });
    expect(wrapper.emitted('select-router')).toEqual([['r-kbd-osm']]);

    const spaceEv = new KeyboardEvent('keydown', {
      key: ' ',
      bubbles: true,
      cancelable: true,
    });
    btnEl.element.dispatchEvent(spaceEv);
    expect(spaceEv.defaultPrevented).toBe(true);
    expect(wrapper.emitted('select-router')).toHaveLength(2);
    wrapper.unmount();
  });

  it('auto-encuadra una sola vez usando fitBounds e invalidateSize sin animación', async () => {
    let capturedMap: L.Map | null = null;
    const origMap = L.map;

    vi.spyOn(L, 'map').mockImplementation((el, opts) => {
      const instance = origMap(el, opts);
      vi.spyOn(instance, 'invalidateSize');
      vi.spyOn(instance, 'fitBounds');
      capturedMap = instance;
      return instance;
    });

    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
      },
    });

    expect(capturedMap).not.toBeNull();
    if (capturedMap) {
      const mapRef = capturedMap as L.Map;
      expect(mapRef.invalidateSize).toHaveBeenCalledWith({ animate: false, pan: false });
      expect(mapRef.fitBounds).toHaveBeenCalledTimes(1);
      expect(mapRef.fitBounds).toHaveBeenCalledWith(
        expect.anything(),
        expect.objectContaining({ padding: [50, 50], maxZoom: 15, animate: false }),
      );

      await wrapper.setProps({
        routers: [
          ...sampleRouters,
          {
            id: 'r-extra',
            tenant_id: 't-1',
            display_name: 'RB5009-Maracay',
            ip_address: '10.0.0.5',
            api_port: 8728,
            ros_version: '7.18',
            admin_state: 'PRODUCTION',
            is_reachable: true,
            latitude: 10.2469,
            longitude: -67.5958,
          },
        ],
      });

      expect(mapRef.fitBounds).toHaveBeenCalledTimes(1);
    }
    wrapper.unmount();
  });

  it('omite flyTo en clic interno y ejecuta flyTo en selección externa', async () => {
    let capturedMap: L.Map | null = null;
    const createdMarkers: L.Marker[] = [];
    const origMap = L.map;
    const origMarker = L.marker;

    vi.spyOn(L, 'map').mockImplementation((el, opts) => {
      const instance = origMap(el, opts);
      vi.spyOn(instance, 'flyTo');
      capturedMap = instance;
      return instance;
    });

    vi.spyOn(L, 'marker').mockImplementation((coords, opts) => {
      const m = origMarker(coords, opts);
      createdMarkers.push(m);
      return m;
    });

    const wrapper = mount(OsmRouterMap, {
      props: {
        routers: sampleRouters,
        selectedRouterId: null,
      },
    });

    expect(capturedMap).not.toBeNull();
    expect(createdMarkers.length).toBe(2);
    createdMarkers[0].fire('click');
    expect(wrapper.emitted('select-router')).toEqual([['r-1']]);

    if (capturedMap) {
      const mapRef = capturedMap as L.Map;
      await wrapper.setProps({ selectedRouterId: 'r-1' });
      expect(mapRef.flyTo).not.toHaveBeenCalled();

      await wrapper.setProps({ selectedRouterId: 'r-2' });
      expect(mapRef.flyTo).toHaveBeenCalledTimes(1);
      expect(mapRef.flyTo).toHaveBeenCalledWith([10.162, -68.0077], 15, { duration: 1 });
    }
    wrapper.unmount();
  });
});
