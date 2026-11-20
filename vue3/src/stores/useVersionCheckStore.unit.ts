// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useVersionCheckStore } from './useVersionCheckStore';
import { useAuthStore } from './useAuthStore';
import { http } from '@/api/httpClient';
import type { UserInfo } from '@/types';

vi.mock('@/api/httpClient', () => ({
  http: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

const BASE_USER: UserInfo = {
  id: '1',
  username: 'tester',
  email: 'tester@rosgrid.local',
  tenant_id: 't-1',
  tenant_slug: 'demo',
  role: 'NOC_MONITOR',
  totp_enabled: false,
};

const OFFICIAL_RELEASES_URL = 'https://github.com/tecno-consultores/RoSGrid/releases';

describe('useVersionCheckStore — Comprobador Pasivo de Versiones (Hito 30.42)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  it('inicializa con valores por defecto seguros', () => {
    const store = useVersionCheckStore();
    expect(store.currentVersion).toBe('1.3.0');
    expect(store.latestVersion).toBeNull();
    expect(store.updateAvailable).toBe(false);
    expect(store.canSeeUpdateNotice).toBe(false);
    expect(store.canTriggerManualCheck).toBe(false);
  });

  it('calcula canSeeUpdateNotice según rol administrativo y disponibilidad de update', () => {
    const store = useVersionCheckStore();
    const auth = useAuthStore();

    store.updateAvailable = true;

    auth.user = { ...BASE_USER, role: 'NOC_MONITOR' };
    expect(store.canSeeUpdateNotice).toBe(false);

    auth.user = { ...BASE_USER, role: 'FIELD_TECH' };
    expect(store.canSeeUpdateNotice).toBe(false);

    auth.user = { ...BASE_USER, role: 'SUPERVISOR' };
    expect(store.canSeeUpdateNotice).toBe(true);

    auth.user = { ...BASE_USER, role: 'TENANT_ADMIN' };
    expect(store.canSeeUpdateNotice).toBe(true);

    auth.user = { ...BASE_USER, role: 'SUPERADMIN_GLOBAL' };
    expect(store.canSeeUpdateNotice).toBe(true);

    store.updateAvailable = false;
    expect(store.canSeeUpdateNotice).toBe(false);
  });

  it('calcula canTriggerManualCheck solo para SUPERADMIN y TENANT_ADMIN', () => {
    const store = useVersionCheckStore();
    const auth = useAuthStore();

    auth.user = { ...BASE_USER, role: 'SUPERVISOR' };
    expect(store.canTriggerManualCheck).toBe(false);

    auth.user = { ...BASE_USER, role: 'TENANT_ADMIN' };
    expect(store.canTriggerManualCheck).toBe(true);

    auth.user = { ...BASE_USER, role: 'SUPERADMIN_GLOBAL' };
    expect(store.canTriggerManualCheck).toBe(true);
  });

  it('applyStatus actualiza reactivamente el estado y resetState lo reinicia', () => {
    const store = useVersionCheckStore();
    store.applyStatus({
      enabled: true,
      current_version: '1.3.0',
      latest_version: '1.4.0',
      update_available: true,
      release_url: 'https://github.com/tecno-consultores/RoSGrid/releases/tag/v1.4.0',
      release_name: 'v1.4.0 Release',
      published_at: '2026-11-20T00:00:00Z',
      last_checked_at: '2026-11-20T01:00:00Z',
      last_status: 'ok',
    });

    expect(store.currentVersion).toBe('1.3.0');
    expect(store.latestVersion).toBe('1.4.0');
    expect(store.updateAvailable).toBe(true);
    expect(store.releaseName).toBe('v1.4.0 Release');

    store.resetState();
    expect(store.latestVersion).toBeNull();
    expect(store.updateAvailable).toBe(false);
    expect(store.lastStatus).toBe('pending');
  });

  it('fetchVersionStatus llama al endpoint GET de forma fail-silent', async () => {
    const store = useVersionCheckStore();
    vi.mocked(http.get).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        enabled: true,
        current_version: '1.3.0',
        latest_version: '1.4.0',
        update_available: true,
        release_url: OFFICIAL_RELEASES_URL,
        release_name: 'v1.4.0',
        published_at: '2026-12-01T00:00:00Z',
        last_checked_at: '2026-12-01T01:00:00Z',
        last_status: 'ok',
      },
    });

    await store.fetchVersionStatus();
    expect(http.get).toHaveBeenCalledWith('/api/v1/system/version-check');
    expect(store.latestVersion).toBe('1.4.0');
  });

  it('refreshVersionCheck llama al endpoint POST de refresh', async () => {
    const store = useVersionCheckStore();
    vi.mocked(http.post).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        enabled: true,
        current_version: '1.3.0',
        latest_version: '1.5.0',
        update_available: true,
        release_url: OFFICIAL_RELEASES_URL,
        release_name: 'v1.5.0',
        published_at: '2026-12-05T00:00:00Z',
        last_checked_at: '2026-12-05T01:00:00Z',
        last_status: 'ok',
      },
    });

    await store.refreshVersionCheck();
    expect(http.post).toHaveBeenCalledWith('/api/v1/system/version-check/refresh', {});
    expect(store.latestVersion).toBe('1.5.0');
    expect(store.isRefreshing).toBe(false);
  });

  it('rechaza release_url fuera del repositorio oficial GitHub de RoSGrid (Spec 117)', () => {
    const store = useVersionCheckStore();
    store.applyStatus({
      enabled: true,
      current_version: '1.3.0',
      latest_version: '1.6.0',
      update_available: true,
      release_url: 'https://evil.example.com/fake-rosgrid-release',
      release_name: 'Phishing',
      published_at: null,
      last_checked_at: null,
      last_status: 'ok',
    });
    expect(store.releaseUrl).toBe(OFFICIAL_RELEASES_URL);

    store.applyStatus({
      enabled: true,
      current_version: '1.3.0',
      latest_version: '1.6.0',
      update_available: true,
      release_url: 'javascript:alert(1)',
      release_name: 'XSS',
      published_at: null,
      last_checked_at: null,
      last_status: 'ok',
    });
    expect(store.releaseUrl).toBe(OFFICIAL_RELEASES_URL);
  });
});
