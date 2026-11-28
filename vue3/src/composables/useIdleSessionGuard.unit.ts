/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, ref } from 'vue';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { useAuthStore } from '@/stores/useAuthStore';
import type { SystemRole } from '@/types';
import { http } from '@/api/httpClient';
import {
  useIdleSessionGuard,
  getIdleTimeoutSecondsForRole,
  isUserIdle,
  isWarningVisible,
  remainingSeconds,
  isPassivePollingPaused,
  resetIdleGuardState,
  type UseIdleSessionGuardOptions,
} from './useIdleSessionGuard';

vi.mock('@/api/httpClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/httpClient')>();
  return {
    ...actual,
    http: {
      ...actual.http,
      get: vi.fn(),
      post: vi.fn(),
    },
  };
});

class MockBroadcastChannel {
  static channels = new Map<string, Set<MockBroadcastChannel>>();
  readonly name: string;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  posted: unknown[] = [];

  constructor(name: string) {
    this.name = name;
    const set = MockBroadcastChannel.channels.get(name) ?? new Set<MockBroadcastChannel>();
    set.add(this);
    MockBroadcastChannel.channels.set(name, set);
  }

  postMessage(data: unknown): void {
    this.posted.push(data);
    const peers = MockBroadcastChannel.channels.get(this.name);
    if (!peers) return;
    for (const peer of peers) {
      if (peer !== this && peer.onmessage) {
        peer.onmessage({ data } as MessageEvent);
      }
    }
  }

  close(): void {
    MockBroadcastChannel.channels.get(this.name)?.delete(this);
  }
}

describe('useIdleSessionGuard', () => {
  const originalBroadcastChannel = globalThis.BroadcastChannel;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-28T12:00:00Z'));
    setActivePinia(createPinia());
    resetIdleGuardState();
    MockBroadcastChannel.channels.clear();
    globalThis.BroadcastChannel = MockBroadcastChannel as unknown as typeof BroadcastChannel;
    vi.mocked(http.get).mockResolvedValue({ data: {} } as never);
    vi.mocked(http.post).mockResolvedValue({ data: {} } as never);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    globalThis.BroadcastChannel = originalBroadcastChannel;
    resetIdleGuardState();
  });

  function createIdleGuardHarness(options?: UseIdleSessionGuardOptions) {
    let api!: ReturnType<typeof useIdleSessionGuard>;
    const IdleGuardHarness = defineComponent({
      setup() {
        api = useIdleSessionGuard(options);
        return {};
      },
      template: '<div />',
    });

    const wrapper = mount(IdleGuardHarness);
    return { wrapper, api };
  }

  function mountGuard(role: SystemRole, initialPath = '/inventory') {
    const authStore = useAuthStore();
    authStore.setAuth(
      {
        id: 'u-1',
        username: 'ops',
        email: 'ops@rosgrid.local',
        role,
        tenant_id: 't-1',
        tenant_slug: 'corp',
        totp_enabled: false,
      },
      'csrf-tok',
      'sid-1',
    );
    const pathRef = ref(initialPath);
    const navigateToLogin = vi.fn();

    const { wrapper, api } = createIdleGuardHarness({
      currentPath: () => pathRef.value,
      navigateToLogin,
    });
    return { wrapper, authStore, pathRef, navigateToLogin, api };
  }

  it('computes 600s for privileged roles and 900s for standard roles', () => {
    expect(getIdleTimeoutSecondsForRole('SUPERADMIN_GLOBAL')).toBe(600);
    expect(getIdleTimeoutSecondsForRole('TENANT_ADMIN')).toBe(600);
    expect(getIdleTimeoutSecondsForRole('SUPERVISOR')).toBe(600);
    expect(getIdleTimeoutSecondsForRole('SUPPORT_L2')).toBe(900);
    expect(getIdleTimeoutSecondsForRole('NOC_MONITOR')).toBe(900);
  });

  it('opens warning at idleTimeoutSeconds - 60s and expires at 0s for privileged role', async () => {
    const { wrapper, authStore, navigateToLogin } = mountGuard('TENANT_ADMIN', '/dashboard');
    const logoutSpy = vi.spyOn(authStore, 'logout').mockResolvedValue();

    // At 539s: still active
    await vi.advanceTimersByTimeAsync(539_000);
    expect(isWarningVisible.value).toBe(false);
    expect(isPassivePollingPaused.value).toBe(false);

    // At 540s (600 - 60): modal opens with 60s countdown & passive polling pauses
    await vi.advanceTimersByTimeAsync(1_000);
    expect(isWarningVisible.value).toBe(true);
    expect(isPassivePollingPaused.value).toBe(true);
    expect(remainingSeconds.value).toBe(60);

    // Advance 59 seconds -> countdown reaches 1
    await vi.advanceTimersByTimeAsync(59_000);
    expect(remainingSeconds.value).toBe(1);
    expect(isUserIdle.value).toBe(false);

    // Final second -> 0s triggers logout and redirect
    await vi.advanceTimersByTimeAsync(1_000);
    expect(remainingSeconds.value).toBe(0);
    expect(isUserIdle.value).toBe(true);
    expect(isWarningVisible.value).toBe(false);
    expect(isPassivePollingPaused.value).toBe(true);
    expect(logoutSpy).toHaveBeenCalledTimes(1);
    expect(navigateToLogin).toHaveBeenCalledWith('/login?reason=idle_timeout');

    wrapper.unmount();
  });

  it('uses 900s timeout for standard SUPPORT_L2 role', async () => {
    const { wrapper } = mountGuard('SUPPORT_L2', '/subscribers');

    await vi.advanceTimersByTimeAsync(600_000);
    expect(isWarningVisible.value).toBe(false);

    await vi.advanceTimersByTimeAsync(240_000);
    expect(isWarningVisible.value).toBe(true);
    expect(remainingSeconds.value).toBe(60);

    wrapper.unmount();
  });

  it('disables idle guard for NOC_MONITOR only while on /noc-wallboard', async () => {
    const { wrapper, pathRef, navigateToLogin } = mountGuard('NOC_MONITOR', '/noc-wallboard');

    await vi.advanceTimersByTimeAsync(1_200_000);
    expect(isWarningVisible.value).toBe(false);
    expect(isUserIdle.value).toBe(false);
    expect(navigateToLogin).not.toHaveBeenCalled();

    // Navigating away from /noc-wallboard enables standard 900s timer
    pathRef.value = '/inventory';
    await vi.advanceTimersByTimeAsync(840_000);
    expect(isWarningVisible.value).toBe(true);

    wrapper.unmount();
  });

  it('throttles user activity events to 1s and resets timer + broadcasts activity', async () => {
    const { wrapper } = mountGuard('TENANT_ADMIN', '/routers');

    // Advance 300s into 540s window
    await vi.advanceTimersByTimeAsync(300_000);

    // Advance 2s to bypass initial throttle and fire pointerdown
    await vi.advanceTimersByTimeAsync(2_000);
    window.dispatchEvent(new Event('pointerdown'));

    // Rapid second event within 1s must be throttled
    const peers = Array.from(MockBroadcastChannel.channels.get('rosgrid-activity') ?? []);
    expect(peers.length).toBe(1);
    const postedBefore = peers[0].posted.length;
    window.dispatchEvent(new Event('keydown'));
    expect(peers[0].posted.length).toBe(postedBefore);

    // Because timer was reset at 302s, advancing 539s from reset does not trigger warning
    await vi.advanceTimersByTimeAsync(539_000);
    expect(isWarningVisible.value).toBe(false);

    // At 540s from reset warning opens
    await vi.advanceTimersByTimeAsync(1_000);
    expect(isWarningVisible.value).toBe(true);

    wrapper.unmount();
  });

  it('synchronizes ACTIVITY and LOGOUT across tabs via BroadcastChannel', async () => {
    const { wrapper, authStore, navigateToLogin } = mountGuard('TENANT_ADMIN', '/routers');
    const clearSpy = vi.spyOn(authStore, 'clearAuth');
    const externalTab = new MockBroadcastChannel('rosgrid-activity');

    await vi.advanceTimersByTimeAsync(500_000);
    externalTab.postMessage({ type: 'ACTIVITY', timestamp: Date.now() });

    // Window was reset, so +100s does not warn yet
    await vi.advanceTimersByTimeAsync(100_000);
    expect(isWarningVisible.value).toBe(false);

    // External LOGOUT closes local session cleanly
    externalTab.postMessage({ type: 'LOGOUT', timestamp: Date.now() });
    expect(isUserIdle.value).toBe(true);
    expect(clearSpy).toHaveBeenCalledTimes(1);
    expect(navigateToLogin).toHaveBeenCalledWith('/login?reason=idle_timeout');

    externalTab.close();
    wrapper.unmount();
  });

  it('continueSession calls /api/v1/auth/me, closes modal and resumes polling', async () => {
    const { wrapper, api } = mountGuard('TENANT_ADMIN', '/routers');

    await vi.advanceTimersByTimeAsync(540_000);
    expect(isWarningVisible.value).toBe(true);
    expect(isPassivePollingPaused.value).toBe(true);

    await api.continueSession();
    expect(http.get).toHaveBeenCalledWith('/api/v1/auth/me');
    expect(isWarningVisible.value).toBe(false);
    expect(isPassivePollingPaused.value).toBe(false);

    wrapper.unmount();
  });

  it('logoutNow logs out immediately and navigates with reason=logged_out', async () => {
    const { wrapper, authStore, navigateToLogin, api } = mountGuard('TENANT_ADMIN', '/routers');
    const logoutSpy = vi.spyOn(authStore, 'logout').mockResolvedValue();

    await api.logoutNow();
    expect(isUserIdle.value).toBe(true);
    expect(logoutSpy).toHaveBeenCalledTimes(1);
    expect(navigateToLogin).toHaveBeenCalledWith('/login?reason=logged_out');

    // Second logoutNow call is idempotent no-op
    await api.logoutNow();
    expect(logoutSpy).toHaveBeenCalledTimes(1);

    wrapper.unmount();
  });

  it('handles unauthenticated guard disable, invalid channel messages, warning activity ignore, and default window fallback', async () => {
    const authStore = useAuthStore();
    const { wrapper, api } = createIdleGuardHarness();
    expect(api.isGuardDisabled.value).toBe(true);
    api.handleUserActivity();

    authStore.setAuth(
      {
        id: 'u-2',
        username: 'ops2',
        email: 'ops2@rosgrid.local',
        role: 'TENANT_ADMIN',
        tenant_id: 't-1',
        tenant_slug: 'corp',
        totp_enabled: false,
      },
      'csrf-2',
      'sid-2',
    );
    await vi.advanceTimersByTimeAsync(0);
    expect(api.isGuardDisabled.value).toBe(false);

    // Invalid broadcast payload is ignored safely
    const peers = Array.from(MockBroadcastChannel.channels.get('rosgrid-activity') ?? []);
    peers[0]?.onmessage?.({ data: null } as MessageEvent);

    // Advance to warning state and verify handleUserActivity is ignored while modal is open
    await vi.advanceTimersByTimeAsync(540_000);
    expect(isWarningVisible.value).toBe(true);
    api.handleUserActivity();
    expect(isWarningVisible.value).toBe(true);

    // continueSession handles network error gracefully without throwing
    vi.mocked(http.get).mockRejectedValueOnce(new Error('timeout'));
    await api.continueSession();
    expect(api.isExtending.value).toBe(false);

    // logoutNow without custom navigateToLogin uses window.location fallback cleanly
    const logoutSpy = vi.spyOn(authStore, 'logout').mockResolvedValue();
    await api.logoutNow();
    expect(logoutSpy).toHaveBeenCalledTimes(1);

    wrapper.unmount();
  });
});
