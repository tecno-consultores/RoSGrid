// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import ConfigTemplateEditorModal from './ConfigTemplateEditorModal.vue';
import { PREDEFINED_TEMPLATES } from './templatePresets';
import { http } from '@/api/httpClient';

const CLIENTE_NTP_KEY = 'CLIENTE_NTP';
const ACTIVA_NTP_DESC = 'Activa el cliente NTP';
const PRESET_SELECT_ID = '#preset-select';
const BTN_PRIMARY_SEL = '.btn-primary';
const ALERT_ERROR_SEL = '.alert--error';
const RAW_JSON_SEL = '#tpl-raw-json';

describe('ConfigTemplateEditorModal.vue — Predefined Templates & Golden Config Editor', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('no es visible en el DOM cuando isOpen es false', () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: false,
      },
    });

    expect(wrapper.find('.modal-backdrop').exists()).toBe(false);
  });

  it('se renderiza accesible con dialog modal cuando isOpen es true', () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    expect(wrapper.find('.modal-backdrop').exists()).toBe(true);
    expect(wrapper.find('[role="dialog"]').attributes('aria-modal')).toBe('true');
    expect(wrapper.find('#template-editor-title').text()).toContain(
      'Nueva Plantilla Golden Config',
    );
  });

  it('contiene la plantilla predefinida CLIENTE_NTP con 4 servidores pool y 5 pasos REST', () => {
    const ntpPreset = PREDEFINED_TEMPLATES.find((p) => p.name === CLIENTE_NTP_KEY);
    expect(ntpPreset).toBeDefined();
    expect(ntpPreset?.category).toBe('SYSTEM');
    expect(ntpPreset?.description).toBe(ACTIVA_NTP_DESC);
    expect(ntpPreset?.variables_schema.length).toBe(4);
    expect(ntpPreset?.rest_steps_template.length).toBe(5);

    expect(ntpPreset?.rest_steps_template[0].endpoint).toBe('system/ntp/client/set');
    expect(ntpPreset?.rest_steps_template[0].method).toBe('POST');
    expect(ntpPreset?.rest_steps_template[1].endpoint).toBe('system/ntp/client/servers');
    expect(ntpPreset?.rest_steps_template[1].method).toBe('PUT');
  });

  it('contiene la plantilla predefinida SYSLOG_CENTRALIZADO_ROSGRID con IP de servidor y 11 pasos REST (10 tópicos canónicos)', () => {
    const syslogPreset = PREDEFINED_TEMPLATES.find((p) => p.name === 'SYSLOG_CENTRALIZADO_ROSGRID');
    expect(syslogPreset).toBeDefined();
    if (!syslogPreset) return;
    expect(syslogPreset.category).toBe('SECURITY');
    expect(syslogPreset.variables_schema.length).toBe(2);
    expect(syslogPreset.variables_schema[0].key).toBe('rosgrid_server_ip');
    expect(syslogPreset.variables_schema[1].key).toBe('rosgrid_syslog_port');
    expect(syslogPreset.rest_steps_template.length).toBe(11);
    const actStep = syslogPreset.rest_steps_template[0];
    const logStep = syslogPreset.rest_steps_template[1];
    expect(actStep?.endpoint).toBe('system/logging/action');
    expect(actStep?.method).toBe('PUT');
    expect(actStep?.payload?.name).toBe('rosgridsyslog');
    expect(actStep?.payload?.['remote-log-format']).toBe('syslog');
    expect(actStep?.payload?.['syslog-facility']).toBe('daemon');
    expect(logStep?.endpoint).toBe('system/logging');
    expect(logStep?.method).toBe('PUT');
    expect(logStep?.payload?.action).toBe('rosgridsyslog');
    expect(syslogPreset.requires_safemode).toBe(true);
  });

  it('contiene la plantilla predefinida SNMP_V2C_MONITOREO_NOC con POST snmp/set canónico de RouterOS v7', () => {
    const snmpPreset = PREDEFINED_TEMPLATES.find((p) => p.name === 'SNMP_V2C_MONITOREO_NOC');
    expect(snmpPreset).toBeDefined();
    if (!snmpPreset) return;
    expect(snmpPreset.category).toBe('SECURITY');
    const snmpSetStep = snmpPreset.rest_steps_template[0];
    const snmpCommStep = snmpPreset.rest_steps_template[1];
    expect(snmpSetStep?.endpoint).toBe('snmp/set');
    expect(snmpSetStep?.method).toBe('POST');
    expect(snmpSetStep?.payload?.enabled).toBe('yes');
    expect(snmpCommStep?.endpoint).toBe('snmp/community/*0');
    expect(snmpCommStep?.method).toBe('PATCH');
    expect(snmpPreset.requires_safemode).toBe(true);
  });

  it('carga la plantilla predefinida SYSLOG_CENTRALIZADO_ROSGRID al seleccionarla en el dropdown', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    const presetSelect = wrapper.find(PRESET_SELECT_ID);
    expect(presetSelect.exists()).toBe(true);

    await presetSelect.setValue('SYSLOG_CENTRALIZADO_ROSGRID');
    await presetSelect.trigger('change');
    await flushPromises();

    const nameInput = wrapper.find('#tpl-name').element as HTMLInputElement;
    expect(nameInput.value).toBe('SYSLOG_CENTRALIZADO_ROSGRID');

    const descInput = wrapper.find('#tpl-desc').element as HTMLTextAreaElement;
    expect(descInput.value).toContain('Syslog remoto');

    const categorySelect = wrapper.find('#tpl-category').element as HTMLSelectElement;
    expect(categorySelect.value).toBe('SECURITY');

    expect(wrapper.find('.alert--success').text()).toContain('SYSLOG_CENTRALIZADO_ROSGRID');
  });

  it('carga la plantilla predefinida CLIENTE_NTP al seleccionarla en el dropdown', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    const presetSelect = wrapper.find(PRESET_SELECT_ID);
    expect(presetSelect.exists()).toBe(true);

    await presetSelect.setValue(CLIENTE_NTP_KEY);
    await presetSelect.trigger('change');
    await flushPromises();

    const nameInput = wrapper.find('#tpl-name').element as HTMLInputElement;
    expect(nameInput.value).toBe(CLIENTE_NTP_KEY);

    const descInput = wrapper.find('#tpl-desc').element as HTMLTextAreaElement;
    expect(descInput.value).toBe(ACTIVA_NTP_DESC);

    const categorySelect = wrapper.find('#tpl-category').element as HTMLSelectElement;
    expect(categorySelect.value).toBe('SYSTEM');

    expect(wrapper.find('.alert--success').text()).toContain('CLIENTE_NTP');
  });

  it('permite cambiar entre pestañas y añadir una variable dinámica', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    const tabs = wrapper.findAll('.tab-btn');
    expect(tabs.length).toBe(4);

    // Pestaña Variables
    await tabs[1].trigger('click');
    expect(wrapper.find('.tab-pane').exists()).toBe(true);

    const addVarBtn = wrapper.find('.btn-add-var');
    if (addVarBtn.exists()) {
      await addVarBtn.trigger('click');
      await flushPromises();
    }

    // Pestaña Pasos
    await tabs[2].trigger('click');
    const addStepBtn = wrapper.find('.btn-add-step');
    if (addStepBtn.exists()) {
      await addStepBtn.trigger('click');
      await flushPromises();
    }

    // Pestaña Preview
    await tabs[3].trigger('click');
    expect(wrapper.find('.preview-box').exists()).toBe(true);
  });

  it('guarda una plantilla válida y emite saved y close', async () => {
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 201,
      data: {
        id: 'tpl-123',
        name: CLIENTE_NTP_KEY,
        category: 'SYSTEM',
        description: ACTIVA_NTP_DESC,
        variables_schema: [],
        rest_steps_template: [
          { method: 'PATCH', endpoint: 'system/ntp/client', payload: { enabled: 'yes' } },
        ],
        requires_safemode: true,
      },
      headers: new Headers(),
    });

    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    await wrapper.find(PRESET_SELECT_ID).setValue(CLIENTE_NTP_KEY);
    await wrapper.find(PRESET_SELECT_ID).trigger('change');
    await flushPromises();

    const saveBtn = wrapper.find(BTN_PRIMARY_SEL);
    await saveBtn.trigger('click');
    await flushPromises();

    expect(http.post).toHaveBeenCalledWith(
      '/api/v1/operations/templates',
      expect.objectContaining({
        name: CLIENTE_NTP_KEY,
        category: 'SYSTEM',
        description: ACTIVA_NTP_DESC,
      }),
    );

    expect(wrapper.emitted('saved')).toBeTruthy();

    vi.advanceTimersByTime(800);
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('emite close al hacer click en el botón de cerrar', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
      },
    });

    await wrapper.find('.btn-close').trigger('click');
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('preserva stepJsonDrafts al escribir JSON inválido, muestra error inline y cierra con Escape', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
        template: null,
      },
    });

    const stepsTabBtn = wrapper
      .findAll('.tab-btn')
      .find((b) => b.text().includes('Pasos de Ejecución'));
    expect(stepsTabBtn).toBeDefined();
    await stepsTabBtn!.trigger('click');

    const addStepBtn = wrapper.findAll('button').find((b) => b.text().includes('+ Agregar Paso'));
    expect(addStepBtn).toBeDefined();
    await addStepBtn!.trigger('click');

    const payloadInput = wrapper.find<HTMLTextAreaElement>('#step-payload-0');
    expect(payloadInput.exists()).toBe(true);

    await payloadInput.setValue('{"invalid":');
    expect(payloadInput.element.value).toBe('{"invalid":');
    const jsonErr = wrapper.find('.step-json-error');
    expect(jsonErr.exists()).toBe(true);
    expect(jsonErr.attributes('role')).toBe('alert');

    await payloadInput.setValue('{"disabled": false}');
    expect(wrapper.find('.step-json-error').exists()).toBe(false);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toBeTruthy();
    wrapper.unmount();
  });

  it('valida campos obligatorios, agrega/elimina variables y pasos, y soporta modo edición PUT y manejo de errores', async () => {
    const putSpy = vi
      .spyOn(http, 'put')
      .mockResolvedValueOnce({
        status: 200,
        data: {
          id: 'tpl-edit-1',
          name: 'DNS_EDIT',
          category: 'NETWORK',
          description: 'Desc editada',
          variables_schema: [],
          rest_steps_template: [{ method: 'PATCH', endpoint: 'ip/dns', payload: {} }],
          requires_safemode: true,
        },
        headers: new Headers(),
      })
      .mockRejectedValueOnce({ detail: 'Fallo al actualizar' });

    const createWrapper = mount(ConfigTemplateEditorModal, {
      props: { isOpen: true, templateToEdit: null },
    });

    // Guardar sin nombre debe mostrar error
    await createWrapper.find(BTN_PRIMARY_SEL).trigger('click');
    expect(createWrapper.find(ALERT_ERROR_SEL).text()).toContain('obligatorio');

    // Nombre válido pero sin descripción
    await createWrapper.find('#tpl-name').setValue('tpl test');
    await createWrapper.find(BTN_PRIMARY_SEL).trigger('click');
    expect(createWrapper.find(ALERT_ERROR_SEL).text()).toContain('descripción');

    // Agregar y eliminar variable
    await createWrapper.findAll('.tab-btn')[1].trigger('click');
    const addVarBtn = createWrapper
      .findAll('button')
      .find((b) => b.text().includes('+ Agregar Variable'));
    await addVarBtn!.trigger('click');
    expect(createWrapper.findAll('.var-item-card').length).toBe(2);
    await createWrapper.find('.var-item-card .btn-icon-danger').trigger('click');
    expect(createWrapper.findAll('.var-item-card').length).toBe(1);

    // Agregar y eliminar paso hasta 0 pasos y validar error
    await createWrapper.findAll('.tab-btn')[2].trigger('click');
    await createWrapper.find('.step-card .btn-icon-danger').trigger('click');
    await createWrapper.find('#tpl-desc').setValue('Desc valida');
    await createWrapper.find(BTN_PRIMARY_SEL).trigger('click');
    expect(createWrapper.find(ALERT_ERROR_SEL).text()).toContain('al menos un paso');

    // Modo raw JSON inválido
    await createWrapper.find('.btn-toggle-mode').trigger('click');
    await createWrapper.find(RAW_JSON_SEL).setValue('{"not":"array"}');
    await createWrapper.find(RAW_JSON_SEL).trigger('input');
    expect(createWrapper.find(ALERT_ERROR_SEL).text()).toContain('arreglo');

    await createWrapper.find(RAW_JSON_SEL).setValue('{bad');
    await createWrapper.find(RAW_JSON_SEL).trigger('input');
    expect(createWrapper.find(ALERT_ERROR_SEL).text()).toContain('inválida');
    createWrapper.unmount();

    // Modo edición PUT exitoso y error
    const editWrapper = mount(ConfigTemplateEditorModal, {
      props: {
        isOpen: true,
        templateToEdit: {
          id: 'tpl-edit-1',
          name: 'DNS_EDIT',
          category: 'NETWORK',
          description: 'Desc inicial',
          variables_schema: [{ key: 'dns', label: 'DNS', default_val: '1.1.1.1' }],
          rest_steps_template: [
            { method: 'PATCH', endpoint: 'ip/dns', payload: { servers: '{{ dns }}' } },
          ],
          requires_safemode: true,
        },
      },
    });
    expect(editWrapper.find('#template-editor-title').text()).toContain(
      'Editar Plantilla Golden Config',
    );
    await editWrapper.find(BTN_PRIMARY_SEL).trigger('click');
    await flushPromises();
    expect(putSpy).toHaveBeenCalledTimes(1);
    expect(editWrapper.emitted('saved')).toBeTruthy();

    await editWrapper.find(BTN_PRIMARY_SEL).trigger('click');
    await flushPromises();
    expect(editWrapper.find(ALERT_ERROR_SEL).text()).toContain('Fallo al actualizar');
    editWrapper.unmount();
  });
});
