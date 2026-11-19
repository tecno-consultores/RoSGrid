/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach } from 'vitest';
import { mount } from '@vue/test-utils';
import RgConfirmModal from './RgConfirmModal.vue';
import { useI18n } from '@/composables/useI18n';

describe('RgConfirmModal.vue — Modal Accesible de Confirmación (WCAG + i18n)', () => {
  beforeEach(() => {
    const { setLocale } = useI18n();
    setLocale('es');
  });

  it('renderiza role="alertdialog", título, mensaje y emite confirm/cancel', async () => {
    const wrapper = mount(RgConfirmModal, {
      props: {
        isOpen: true,
        title: 'Confirmar eliminación',
        message: '¿Deseas revocar el acceso del operador?',
        confirmLabel: 'Sí, eliminar',
        variant: 'danger',
      },
    });

    const dialog = wrapper.find('[role="alertdialog"]');
    expect(dialog.exists()).toBe(true);
    expect(dialog.attributes('aria-modal')).toBe('true');
    expect(dialog.classes()).toContain('rg-confirm-modal--danger');
    expect(wrapper.text()).toContain('Confirmar eliminación');
    expect(wrapper.text()).toContain('¿Deseas revocar el acceso del operador?');

    await wrapper.find('.btn-confirm-accept').trigger('click');
    expect(wrapper.emitted('confirm')).toHaveLength(1);

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    expect(wrapper.emitted('cancel')).toHaveLength(1);

    wrapper.unmount();
  });

  it('cierra al presionar Escape cuando no está ocupado (isBusy=false) y bloquea al estar ocupado', async () => {
    const wrapper = mount(RgConfirmModal, {
      props: {
        isOpen: true,
        message: 'Confirmar operación',
        isBusy: true,
      },
    });

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('cancel')).toBeUndefined();

    await wrapper.setProps({ isBusy: false });
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('cancel')).toHaveLength(1);

    wrapper.unmount();
  });

  it('traduce etiquetas por defecto según locale en/es', async () => {
    const { setLocale } = useI18n();
    const wrapper = mount(RgConfirmModal, {
      props: {
        isOpen: true,
        message: 'Action test',
      },
    });

    expect(wrapper.text()).toContain('Confirmar acción operativa');
    expect(wrapper.find('.btn-confirm-cancel').text()).toBe('Cancelar');

    setLocale('en');
    await wrapper.vm.$nextTick();
    expect(wrapper.text()).toContain('Confirm operational action');
    expect(wrapper.find('.btn-confirm-cancel').text()).toBe('Cancel');

    wrapper.unmount();
  });
});
