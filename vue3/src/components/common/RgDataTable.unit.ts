/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach } from 'vitest';
import { mount } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import RgDataTable from './RgDataTable.vue';
import { useI18n } from '@/composables/useI18n';
import type { TableColumn } from '@/types';

interface TestRow extends Record<string, unknown> {
  id: string;
  name: string;
  ip?: string;
  status?: string;
  disabled?: boolean;
  invalid?: boolean;
  dynamic?: boolean;
  running?: boolean;
}

describe('RgDataTable.vue — WinBox 32px / Táctil 44px & RouterOS Flags', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  const columns: TableColumn<Record<string, unknown>>[] = [
    { key: 'name', label: 'Nombre', sortable: true, formatter: (row) => `dev:${row.name}` },
    { key: 'ip', label: 'Dirección IP', align: 'center' },
    { key: 'status', label: 'Estado', align: 'right' },
  ];

  const sampleRows: TestRow[] = [
    { id: '1', name: 'ether1', ip: '10.0.0.1', status: 'up', running: true },
    { id: '2', name: 'ether2', ip: '', status: '', disabled: true },
    { id: '3', name: 'ether3', ip: '10.0.0.3', status: 'invalid', invalid: true, dynamic: true },
    { id: '4', name: 'ether4', ip: undefined, status: undefined },
  ];

  it('renderiza encabezados y filas correctamente con accesibilidad WCAG', () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
        caption: 'Interfaces de Red',
      },
    });

    expect(wrapper.find('caption').text()).toBe('Interfaces de Red');
    expect(wrapper.findAll('th').length).toBe(4);
    expect(wrapper.findAll('tbody tr.rg-table-row').length).toBe(4);
  });

  it('renderiza insignias RouterOS v7 ([D], [X], [I], [R]) según banderas de fila', () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
      },
    });

    const rows = wrapper.findAll('tbody tr.rg-table-row');
    expect(rows[0].find('.rg-flag--r').exists()).toBe(true);
    expect(rows[0].find('.rg-flag--r').text()).toBe('[R]');
    expect(rows[1].find('.rg-flag--x').exists()).toBe(true);
    expect(rows[1].find('.rg-flag--x').text()).toBe('[X]');
    expect(rows[2].find('.rg-flag--d').exists()).toBe(true);
    expect(rows[2].find('.rg-flag--d').text()).toBe('[D]');
    expect(rows[2].find('.rg-flag--i').exists()).toBe(true);
    expect(rows[2].find('.rg-flag--i').text()).toBe('[I]');
  });

  it('emite select-row al hacer click en una fila', async () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
      },
    });

    await wrapper.findAll('tbody tr.rg-table-row')[0].trigger('click');
    expect(wrapper.emitted('select-row')).toBeTruthy();
    expect(wrapper.emitted('select-row')?.[0][0]).toEqual(sampleRows[0]);
  });

  it('permite alternar densidad de tabla con el botón del toolbar', async () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
      },
    });

    const toggleBtn = wrapper.find('.rg-density-toggle');
    expect(toggleBtn.exists()).toBe(true);
    await toggleBtn.trigger('click');
  });

  it('soporta reordenamiento por botones de flechas y Drag & Drop cuando sortableRows es true', async () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
        sortableRows: true,
      },
    });

    const arrows = wrapper.findAll('.btn-arrow');
    expect(arrows.length).toBeGreaterThan(0);
    // Click en primera flecha hacia arriba (límite superior, no debe mover)
    await arrows[0].trigger('click');
    // Click en mover hacia abajo en primera fila
    await arrows[1].trigger('click');
    expect(wrapper.emitted('reorder')).toBeTruthy();
    // Click en última flecha hacia abajo (límite inferior, no debe mover)
    await arrows[arrows.length - 1].trigger('click');

    // Simular drag and drop
    const rows = wrapper.findAll('tbody tr.rg-table-row');
    // Drop en misma fila (sin reorder)
    await rows[0].trigger('dragstart', { dataTransfer: { effectAllowed: '' } });
    await rows[0].trigger('drop');

    // Drop sin haber iniciado drag (draggedIndex === null)
    await rows[1].trigger('drop');

    // Drag sin dataTransfer
    await rows[0].trigger('dragstart', {});

    // Drag y drop exitoso entre filas distintas
    await rows[0].trigger('dragstart', { dataTransfer: { effectAllowed: '' } });
    await rows[1].trigger('dragover');
    await rows[1].trigger('drop');
    expect(wrapper.emitted('reorder')?.length).toBeGreaterThan(1);
  });

  it('activa Virtual Scrolling cuando rows > 100 limitando filas y respondiendo al scroll', async () => {
    const manyRows: TestRow[] = Array.from({ length: 150 }, (_, i) => ({
      id: `row-${i}`,
      name: `iface-${i}`,
      ip: `10.0.0.${i}`,
      status: 'up',
    }));

    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: manyRows,
      },
    });

    const renderedRows = wrapper.findAll('tbody tr.rg-table-row');
    expect(renderedRows.length).toBeLessThan(150);
    expect(renderedRows.length).toBeGreaterThan(0);

    const scrollContainer = wrapper.find('.rg-table-scroll');
    await scrollContainer.trigger('scroll');
  });

  it('permite expandir y colapsar detalles de fila en modo comfortable', async () => {
    const { useThemeAndLayoutStore } = await import('@/stores/useThemeAndLayoutStore');
    const themeStore = useThemeAndLayoutStore();
    themeStore.setTableDensityMode('comfortable');

    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
      },
    });

    const expandBtn = wrapper.find('.btn-details-toggle');
    expect(expandBtn.exists()).toBe(true);
    await expandBtn.trigger('click');
    expect(wrapper.find('.rg-row-details').exists()).toBe(true);
    await expandBtn.trigger('click');
    expect(wrapper.find('.rg-row-details').exists()).toBe(false);
  });

  it('renderiza el slot de acciones personalizadas cuando se proporciona y filtra columna actions duplicada', () => {
    const colsWithActions: TableColumn<Record<string, unknown>>[] = [
      ...columns,
      { key: 'actions', label: 'Acciones', align: 'center' },
    ];
    const wrapper = mount(RgDataTable, {
      props: {
        columns: colsWithActions,
        rows: sampleRows,
      },
      slots: {
        actions: '<button class="btn-table-action">✏️ Editar</button>',
      },
    });
    expect(wrapper.findAll('.col-custom-actions').length).toBe(5);
    expect(wrapper.find('.btn-table-action').exists()).toBe(true);
    const headers = wrapper.findAll('th').map((th) => th.text());
    expect(headers.filter((h) => h === 'Acciones').length).toBe(1);
  });

  it('renderiza el Empty State táctico (Refactoring UI) cuando rows está vacío y soporta slot personalizado', () => {
    const defaultEmptyWrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: [],
        emptyMessage: 'No hay reglas de firewall registradas.',
      },
    });

    const emptyBox = defaultEmptyWrapper.find('.rg-table-empty');
    expect(emptyBox.exists()).toBe(true);
    expect(emptyBox.attributes('role')).toBe('status');
    expect(emptyBox.text()).toContain('No hay reglas de firewall registradas.');

    const customSlotWrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: [],
      },
      slots: {
        empty: '<div class="custom-empty-cta">+ Crear Primera Regla</div>',
      },
    });

    expect(customSlotWrapper.find('.custom-empty-cta').exists()).toBe(true);
    expect(customSlotWrapper.find('.custom-empty-cta').text()).toBe('+ Crear Primera Regla');
  });

  it('expone región desplazable responsive (.table-wrapper y role="region") para viewports estrechos', () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
        ariaLabel: 'Tabla Responsive NOC',
      },
    });

    const scrollRegion = wrapper.find('.rg-table-scroll');
    expect(scrollRegion.exists()).toBe(true);
    expect(scrollRegion.classes()).toContain('table-wrapper');
    expect(scrollRegion.attributes('role')).toBe('region');
    expect(scrollRegion.attributes('aria-label')).toBe('Tabla Responsive NOC');
  });

  it('inyecta data-label en cada celda td.rg-data y aplica la clase num-col a columnas alineadas a la derecha (Hito 27.15)', () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
      },
    });

    const firstRowCells = wrapper.findAll('tbody tr.rg-table-row:first-child td.rg-data');
    expect(firstRowCells.length).toBe(3);
    expect(firstRowCells[0].attributes('data-label')).toBe('Nombre');
    expect(firstRowCells[0].classes()).not.toContain('num-col');
    expect(firstRowCells[2].attributes('data-label')).toBe('Estado');
    expect(firstRowCells[2].classes()).toContain('num-col');
  });

  it('soporta selección múltiple por fila y selección global cuando selectable es true (Spec 54 — 27.16.5)', async () => {
    const wrapper = mount(RgDataTable, {
      props: {
        columns,
        rows: sampleRows,
        selectable: true,
        selectedKeys: ['1'],
      },
    });

    const selectAllCheckbox = wrapper.find('.rg-checkbox-select-all');
    expect(selectAllCheckbox.exists()).toBe(true);
    const rowCheckboxes = wrapper.findAll('.rg-checkbox-row');
    expect(rowCheckboxes.length).toBe(4);

    // Desmarcar fila '1'
    await rowCheckboxes[0].trigger('change');
    expect(wrapper.emitted('update:selectedKeys')?.[0]).toEqual([[]]);

    // Marcar fila '2'
    await rowCheckboxes[1].trigger('change');
    expect(wrapper.emitted('update:selectedKeys')?.[1]).toEqual([['1', '2']]);

    // Seleccionar todas
    await selectAllCheckbox.trigger('change');
    expect(wrapper.emitted('update:selectedKeys')?.[2]).toEqual([['1', '2', '3', '4']]);

    // Si todas están seleccionadas y se pulsa select-all, desmarca todas
    await wrapper.setProps({ selectedKeys: ['1', '2', '3', '4'] });
    await selectAllCheckbox.trigger('change');
    expect(wrapper.emitted('update:selectedKeys')?.[3]).toEqual([[]]);
  });

  it('soporta reordenamiento por teclado Alt+Arrow, colspan dinámico exacto, WCAG 2.5.3 e i18n', async () => {
    const { setLocale } = useI18n();
    setLocale('es');

    const mobileCols: TableColumn[] = [
      { key: 'id', label: 'ID' },
      { key: 'name', label: 'Nombre' },
      { key: 'secret', label: 'Detalle' },
    ];
    const twoRows = [
      { id: '1', name: 'Rule-1', secret: 'Sec-1' },
      { id: '2', name: 'Rule-2', secret: 'Sec-2' },
    ];

    const wrapper = mount(RgDataTable, {
      props: {
        columns: mobileCols,
        rows: twoRows,
        rowKey: 'id',
        selectable: true,
        sortableRows: true,
      },
      slots: {
        actions: '<span>Act</span>',
      },
    });

    const dataRows = wrapper.findAll('tr.rg-table-row');
    expect(dataRows[0].attributes('tabindex')).toBe('0');

    await dataRows[0].trigger('keydown', { key: 'ArrowDown', altKey: true });
    await dataRows[1].trigger('keydown', { key: 'ArrowUp', altKey: true });
    const reorders = wrapper.emitted('reorder');
    expect(reorders).toHaveLength(2);
    expect(reorders?.[0]).toEqual([{ fromIndex: 0, toIndex: 1, row: twoRows[0] }]);
    expect(reorders?.[1]).toEqual([{ fromIndex: 1, toIndex: 0, row: twoRows[1] }]);

    // Botones de reordenamiento con aria-label diferenciado por fila
    const arrowBtns = wrapper.findAll('.btn-arrow');
    expect(arrowBtns.some((b) => b.attributes('aria-label')?.includes('fila 1'))).toBe(true);
    expect(arrowBtns.some((b) => b.attributes('aria-label')?.includes('fila 2'))).toBe(true);

    // WCAG 2.5.3 Label in Name en densidad; asegurar modo cómodo para detalles y colspan exacto
    const densityBtn = wrapper.find('.rg-density-toggle');
    expect(densityBtn.attributes('aria-label')).toContain('Compacta (32px)');
    if (!wrapper.find('.btn-details-toggle').exists()) {
      await densityBtn.trigger('click');
    }
    expect(densityBtn.attributes('aria-label')).toContain('Cómoda (44px)');

    const detailsBtn = wrapper.find('.btn-details-toggle');
    expect(detailsBtn.exists()).toBe(true);
    expect(detailsBtn.attributes('aria-label')).toContain('+ Ver');

    // Colspan exacto en fila expandida: drag(1) + select(1) + flags(1) + 3 visible cols + actions(1) + details(1) = 8
    await detailsBtn.trigger('click');
    const detailTd = wrapper.find('tr.rg-row-details td');
    expect(detailTd.exists()).toBe(true);
    expect(detailTd.attributes('colspan')).toBe('8');
    expect(detailTd.attributes('colspan')).toBe(String(wrapper.findAll('thead th').length));

    setLocale('en');
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.rg-density-toggle').attributes('aria-label')).toContain(
      'Comfortable (44px)',
    );
    expect(wrapper.find('.btn-arrow[disabled]').attributes('aria-label')).toContain('row 1');
    setLocale('es');
  });

  it('ordena columnas col.sortable con aria-sort y evalúa isRosTruthy correctamente', async () => {
    const sortCols: TableColumn<Record<string, unknown>>[] = [
      { key: 'name', label: 'Nombre', sortable: true },
      { key: 'metric', label: 'Métrica', sortable: true },
    ];
    const rows = [
      { id: '1', name: 'ether10', metric: 20, running: 'yes', disabled: 'false' },
      { id: '2', name: 'ether2', metric: 5, dynamic: 'true', invalid: 'no' },
    ];

    const wrapper = mount(RgDataTable, {
      props: { columns: sortCols, rows },
    });

    const trsInitial = wrapper.findAll('tbody tr.rg-table-row');
    expect(trsInitial[0].find('.rg-flag--r').exists()).toBe(true);
    expect(trsInitial[0].find('.rg-flag--x').exists()).toBe(false);
    expect(trsInitial[1].find('.rg-flag--d').exists()).toBe(true);
    expect(trsInitial[1].find('.rg-flag--i').exists()).toBe(false);

    const sortBtns = wrapper.findAll('.rg-sort-btn');
    expect(sortBtns).toHaveLength(2);
    const metricTh = wrapper.findAll('thead th')[2];
    expect(metricTh.attributes('aria-sort')).toBe('none');

    await sortBtns[1].trigger('click');
    expect(metricTh.attributes('aria-sort')).toBe('ascending');
    expect(wrapper.findAll('tbody tr.rg-table-row')[0].text()).toContain('ether2');

    await sortBtns[1].trigger('click');
    expect(metricTh.attributes('aria-sort')).toBe('descending');
    expect(wrapper.findAll('tbody tr.rg-table-row')[0].text()).toContain('ether10');

    await sortBtns[1].trigger('click');
    expect(metricTh.attributes('aria-sort')).toBe('none');
  });
});
