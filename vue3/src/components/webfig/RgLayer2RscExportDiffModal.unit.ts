// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect } from 'vitest';
import { mount } from '@vue/test-utils';
import RgLayer2RscExportDiffModal from './RgLayer2RscExportDiffModal.vue';

describe('RgLayer2RscExportDiffModal.vue (Spec 54 — 27.16.6)', () => {
  const sampleExport = {
    ros_path: 'certificate',
    exported_rsc: '/certificate\nadd name=rosgrid-ca common-name=rosgrid-ca trusted=yes',
    baseline_rsc: '/certificate\nadd name=rosgrid-ca common-name=rosgrid-ca trusted=no',
    unified_diff:
      '--- backup/certificate.rsc\n+++ live/certificate.rsc\n@@ -1,2 +1,2 @@\n-add name=rosgrid-ca common-name=rosgrid-ca trusted=no\n+add name=rosgrid-ca common-name=rosgrid-ca trusted=yes',
    has_drift: true,
    backup_timestamp: '2026-10-30T12:00:00Z',
  };

  it('renderiza script .rsc y alterna a la pestaña de Diff unificado coloreado', async () => {
    const wrapper = mount(RgLayer2RscExportDiffModal, {
      props: {
        isOpen: true,
        exportData: sampleExport,
      },
    });

    expect(wrapper.find('#layer2-rsc-code').text()).toContain('add name=rosgrid-ca');
    expect(wrapper.find('.drift-badge--warn').exists()).toBe(true);

    await wrapper.find('#tab-rsc-diff').trigger('click');
    expect(wrapper.find('#layer2-rsc-diff-view').exists()).toBe(true);
    expect(wrapper.findAll('.diff-line--add').length).toBeGreaterThan(0);
    expect(wrapper.findAll('.diff-line--del').length).toBeGreaterThan(0);

    await wrapper.find('#btn-copy-rsc').trigger('click');
    await wrapper.find('.btn-close').trigger('click');
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('emite refresh al cambiar opciones, muestra estado sin drift y cierra con Escape', async () => {
    const wrapper = mount(RgLayer2RscExportDiffModal, {
      props: {
        isOpen: true,
        isLoading: false,
        exportData: {
          ros_path: 'ip/dns',
          exported_rsc: '/ip dns',
          baseline_rsc: '/ip dns',
          unified_diff: '',
          has_drift: false,
          backup_timestamp: '2026-10-30T12:00:00Z',
        },
      },
    });

    expect(wrapper.find('.drift-badge--ok').exists()).toBe(true);
    await wrapper.find('#tab-rsc-diff').trigger('click');
    expect(wrapper.find('.no-diff-msg').exists()).toBe(true);

    const checkboxes = wrapper.findAll('.opt-label input[type="checkbox"]');
    await checkboxes[0].setValue(false);
    expect(wrapper.emitted('refresh')?.[0][0]).toEqual({ compact: false, hide_sensitive: true });

    await wrapper.find('#btn-copy-rsc').trigger('click');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toBeTruthy();
    wrapper.unmount();
  });
});
