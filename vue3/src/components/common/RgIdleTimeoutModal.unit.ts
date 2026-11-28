/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, afterEach } from 'vitest';
import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import RgIdleTimeoutModal from './RgIdleTimeoutModal.vue';

describe('RgIdleTimeoutModal.vue', () => {
  let wrapper: ReturnType<typeof mount> | null = null;

  afterEach(() => {
    if (wrapper) {
      wrapper.unmount();
      wrapper = null;
    }
  });

  it('does not render dialog when isOpen is false', () => {
    wrapper = mount(RgIdleTimeoutModal, {
      props: { isOpen: false, remainingSeconds: 60 },
    });
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false);
  });

  it('renders accessible WCAG 2.1 AA dialog with countdown and auto-focuses continue button', async () => {
    wrapper = mount(RgIdleTimeoutModal, {
      attachTo: document.body,
      props: { isOpen: true, remainingSeconds: 42 },
    });
    await nextTick();
    await nextTick();

    const dialog = wrapper.find('[role="dialog"]');
    expect(dialog.exists()).toBe(true);
    expect(dialog.attributes('aria-modal')).toBe('true');
    expect(dialog.attributes('aria-labelledby')).toBe('idle-timeout-title');
    expect(dialog.attributes('aria-describedby')).toBe('idle-timeout-desc');

    expect(wrapper.find('[role="timer"]').text()).toContain('42s');
    const continueBtn = wrapper.find('#btn-idle-continue').element as HTMLButtonElement;
    expect(document.activeElement).toBe(continueBtn);
  });

  it('emits continue and logout events on button clicks', async () => {
    wrapper = mount(RgIdleTimeoutModal, {
      props: { isOpen: true, remainingSeconds: 30 },
    });

    await wrapper.find('#btn-idle-continue').trigger('click');
    await wrapper.find('#btn-idle-logout').trigger('click');

    expect(wrapper.emitted('continue')).toHaveLength(1);
    expect(wrapper.emitted('logout')).toHaveLength(1);
  });

  it('handles Escape to continue and traps Tab focus between action buttons', async () => {
    wrapper = mount(RgIdleTimeoutModal, {
      attachTo: document.body,
      props: { isOpen: true, remainingSeconds: 25 },
    });
    await nextTick();
    await nextTick();

    const logoutBtn = wrapper.find('#btn-idle-logout').element as HTMLButtonElement;
    const continueBtn = wrapper.find('#btn-idle-continue').element as HTMLButtonElement;

    // Tab from last button wraps to first button (logoutBtn)
    continueBtn.focus();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(document.activeElement).toBe(logoutBtn);

    // Shift+Tab from first button wraps to last button (continueBtn)
    logoutBtn.focus();
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true }),
    );
    expect(document.activeElement).toBe(continueBtn);

    // Escape emits continue
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(wrapper.emitted('continue')).toHaveLength(1);
  });

  it('disables buttons and ignores Escape while isExtending is true', async () => {
    wrapper = mount(RgIdleTimeoutModal, {
      props: { isOpen: true, remainingSeconds: 10, isExtending: true },
    });

    const continueBtn = wrapper.find('#btn-idle-continue');
    const logoutBtn = wrapper.find('#btn-idle-logout');
    expect((continueBtn.element as HTMLButtonElement).disabled).toBe(true);
    expect((logoutBtn.element as HTMLButtonElement).disabled).toBe(true);
    expect(continueBtn.text()).toContain('Renovando');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(wrapper.emitted('continue')).toBeUndefined();

    // Tab while extending (buttons disabled) does not throw or move focus
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(wrapper.emitted('logout')).toBeUndefined();
  });

  it('ignores keydown events when modal is closed', () => {
    wrapper = mount(RgIdleTimeoutModal, {
      props: { isOpen: false, remainingSeconds: 60 },
    });

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(wrapper.emitted('continue')).toBeUndefined();
    expect(wrapper.emitted('logout')).toBeUndefined();
  });
});
