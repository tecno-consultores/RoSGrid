// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { defineComponent } from 'vue';
import { useManagedTimers } from './useManagedTimers';

const TestComp = defineComponent({
  props: {
    autoPendingTimeout: {
      type: Function as unknown as () => (() => void) | undefined,
      default: undefined,
    },
    autoPendingInterval: {
      type: Function as unknown as () => (() => void) | undefined,
      default: undefined,
    },
  },
  setup(props) {
    const timers = useManagedTimers();
    if (props.autoPendingTimeout) {
      timers.setManagedTimeout(props.autoPendingTimeout, 3000);
    }
    if (props.autoPendingInterval) {
      timers.setManagedInterval(props.autoPendingInterval, 500);
    }
    return timers;
  },
  template: '<div />',
});

describe('useManagedTimers — Registro Centralizado de Temporizadores', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('ejecuta timeouts e intervals y permite cancelación manual explícita', () => {
    const timeoutCb = vi.fn();
    const cancelledTimeoutCb = vi.fn();
    const intervalCb = vi.fn();

    const wrapper = mount(TestComp);
    const api = wrapper.vm;

    api.setManagedTimeout(timeoutCb, 500);
    const hCancel = api.setManagedTimeout(cancelledTimeoutCb, 500);
    const hInterval = api.setManagedInterval(intervalCb, 1000);

    expect(api.activeTimeoutCount()).toBe(2);
    expect(api.activeIntervalCount()).toBe(1);

    api.clearManagedTimeout(hCancel);
    api.clearManagedTimeout(null);
    api.clearManagedInterval(undefined);
    expect(api.activeTimeoutCount()).toBe(1);

    vi.advanceTimersByTime(1000);
    expect(timeoutCb).toHaveBeenCalledTimes(1);
    expect(cancelledTimeoutCb).not.toHaveBeenCalled();
    expect(intervalCb).toHaveBeenCalledTimes(1);
    expect(api.activeTimeoutCount()).toBe(0);

    api.clearManagedInterval(hInterval);
    expect(api.activeIntervalCount()).toBe(0);
    vi.advanceTimersByTime(2000);
    expect(intervalCb).toHaveBeenCalledTimes(1);

    wrapper.unmount();
  });

  it('limpia timeouts e intervals pendientes al desmontar el componente', () => {
    const pendingTimeout = vi.fn();
    const pendingInterval = vi.fn();

    const wrapper = mount(TestComp, {
      props: {
        autoPendingTimeout: pendingTimeout,
        autoPendingInterval: pendingInterval,
      },
    });
    expect(wrapper.vm.activeTimeoutCount()).toBe(1);
    expect(wrapper.vm.activeIntervalCount()).toBe(1);

    wrapper.unmount();
    expect(wrapper.vm.activeTimeoutCount()).toBe(0);
    expect(wrapper.vm.activeIntervalCount()).toBe(0);

    vi.advanceTimersByTime(5000);
    expect(pendingTimeout).not.toHaveBeenCalled();
    expect(pendingInterval).not.toHaveBeenCalled();
  });

  it('funciona fuera de instancia de componente y permite clearAllTimers manual', () => {
    const cb = vi.fn();
    const timers = useManagedTimers();
    timers.setManagedTimeout(cb, 200);
    timers.setManagedInterval(cb, 200);
    expect(timers.activeTimeoutCount()).toBe(1);
    expect(timers.activeIntervalCount()).toBe(1);

    timers.clearAllTimers();
    expect(timers.activeTimeoutCount()).toBe(0);
    expect(timers.activeIntervalCount()).toBe(0);
    vi.advanceTimersByTime(1000);
    expect(cb).not.toHaveBeenCalled();
  });
});
