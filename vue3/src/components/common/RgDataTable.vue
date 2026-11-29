<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts" generic="T extends object = Record<string, unknown>">
  /* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
  import { computed, onBeforeUnmount, onMounted, ref, useSlots } from 'vue';
  import { useThemeAndLayoutStore } from '@/stores/useThemeAndLayoutStore';
  import { useI18n } from '@/composables/useI18n';
  import type { TableColumn, TableRowFlags } from '@/types';

  const props = withDefaults(
    defineProps<{
      columns: Array<TableColumn<T> | TableColumn>;
      rows: T[];
      rowKey?: string;
      sortableRows?: boolean;
      selectable?: boolean;
      selectedKeys?: string[];
      selectedKey?: string | null;
      ariaLabel?: string;
      caption?: string;
      emptyMessage?: string;
    }>(),
    {
      rowKey: 'id',
      sortableRows: false,
      selectable: false,
      selectedKeys: () => [],
      selectedKey: null,
      ariaLabel: 'Tabla de datos técnicos',
      caption: 'Listado de recursos MikroTik',
      emptyMessage: 'No se encontraron registros para mostrar en esta vista.',
    },
  );

  const emit = defineEmits<{
    (e: 'select-row', row: T): void;
    (e: 'update:selectedKeys', keys: string[]): void;
    (e: 'reorder', payload: { fromIndex: number; toIndex: number; row: T }): void;
  }>();

  defineSlots<{
    default?(): unknown;
    actions?(props: { row: T }): unknown;
    empty?(): unknown;
  }>();

  const themeStore = useThemeAndLayoutStore();
  const { t } = useI18n();
  const slots = useSlots();

  // Filtrar columna 'actions' duplicada cuando se usa el slot #actions
  const dataColumns = computed(() => props.columns.filter((c) => c.key !== 'actions'));

  const totalVisibleColumns = computed(
    () =>
      dataColumns.value.length +
      1 +
      (props.selectable ? 1 : 0) +
      (props.sortableRows ? 1 : 0) +
      (slots.actions ? 1 : 0) +
      (themeStore.effectiveTableDensity === 'comfortable' ? 1 : 0),
  );

  const densityVisibleLabel = computed(() =>
    themeStore.effectiveTableDensity === 'compact'
      ? t('data_table.density_compact', 'Compacta (32px)')
      : t('data_table.density_comfortable', 'Cómoda (44px)'),
  );

  // Virtual Scrolling Nativo (> 100 filas)
  const scrollContainerRef = ref<HTMLElement | null>(null);
  const scrollTop = ref<number>(0);
  const containerHeight = ref<number>(480);
  const expandedRowKeys = ref<Set<string>>(new Set());

  const sortKey = ref<string | null>(null);
  const sortDirection = ref<'ascending' | 'descending' | 'none'>('none');

  function toggleColumnSort(col: TableColumn<T> | TableColumn): void {
    if (!col.sortable) return;
    if (sortKey.value !== col.key) {
      sortKey.value = col.key;
      sortDirection.value = 'ascending';
      return;
    }
    if (sortDirection.value === 'ascending') {
      sortDirection.value = 'descending';
    } else if (sortDirection.value === 'descending') {
      sortDirection.value = 'none';
      sortKey.value = null;
    } else {
      sortDirection.value = 'ascending';
    }
  }

  function isAsciiDigitsOnly(part: string): boolean {
    if (part.length === 0) return false;
    for (let i = 0; i < part.length; i++) {
      const code = part.charCodeAt(i);
      if (code < 48 || code > 57) return false;
    }
    return true;
  }

  function isPlainDecimalString(str: string): boolean {
    const unsigned = str.startsWith('-') ? str.slice(1) : str;
    if (unsigned === '') return false;
    const dotIndex = unsigned.indexOf('.');
    if (dotIndex === -1) {
      return isAsciiDigitsOnly(unsigned);
    }
    return (
      isAsciiDigitsOnly(unsigned.slice(0, dotIndex)) &&
      isAsciiDigitsOnly(unsigned.slice(dotIndex + 1))
    );
  }

  function resolveSortableValue(row: T, key: string): string | number {
    const rec = row as Record<string, unknown>;
    const raw = rec[key];
    if (raw === null || raw === undefined) return '';
    if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
    if (typeof raw === 'boolean') return raw ? 1 : 0;
    const str = String(raw).trim();
    if (isPlainDecimalString(str)) {
      const parsed = Number(str);
      if (Number.isFinite(parsed)) return parsed;
    }
    return str.toLowerCase();
  }

  const sortedRows = computed<T[]>(() => {
    const key = sortKey.value;
    if (!key || sortDirection.value === 'none') return props.rows;
    const factor = sortDirection.value === 'ascending' ? 1 : -1;
    return [...props.rows].sort((a, b) => {
      const va = resolveSortableValue(a, key);
      const vb = resolveSortableValue(b, key);
      if (typeof va === 'number' && typeof vb === 'number') {
        return (va - vb) * factor;
      }
      return String(va).localeCompare(String(vb), undefined, { numeric: true }) * factor;
    });
  });

  const isVirtualActive = computed(() => sortedRows.value.length > 100);

  const rowHeight = computed(() => {
    return themeStore.effectiveTableDensity === 'compact' ? 32 : 44;
  });

  const totalRows = computed(() => sortedRows.value.length);

  const visibleRange = computed(() => {
    if (!isVirtualActive.value) {
      return { start: 0, end: totalRows.value };
    }
    const itemH = rowHeight.value;
    const start = Math.max(0, Math.floor(scrollTop.value / itemH) - 10);
    const visibleCount = Math.ceil(containerHeight.value / itemH) + 20;
    const end = Math.min(totalRows.value, start + visibleCount);
    return { start, end };
  });

  const topSpacerHeight = computed(() => {
    if (!isVirtualActive.value) return 0;
    return visibleRange.value.start * rowHeight.value;
  });

  const bottomSpacerHeight = computed(() => {
    if (!isVirtualActive.value) return 0;
    return (totalRows.value - visibleRange.value.end) * rowHeight.value;
  });

  const visibleRows = computed(() => {
    if (!isVirtualActive.value) {
      return sortedRows.value;
    }
    return sortedRows.value.slice(visibleRange.value.start, visibleRange.value.end);
  });

  function handleScroll(e: Event): void {
    const target = e.target as HTMLElement;
    scrollTop.value = target.scrollTop;
  }

  let scrollResizeObserver: ResizeObserver | null = null;

  onMounted(() => {
    const el = scrollContainerRef.value;
    if (!el) return;
    containerHeight.value = el.clientHeight || 480;
    if (typeof ResizeObserver !== 'undefined') {
      scrollResizeObserver = new ResizeObserver((entries) => {
        for (const entry of entries) {
          const h = entry.contentRect.height || el.clientHeight;
          if (h > 0) containerHeight.value = h;
        }
      });
      scrollResizeObserver.observe(el);
    }
  });

  onBeforeUnmount(() => {
    if (scrollResizeObserver) {
      scrollResizeObserver.disconnect();
      scrollResizeObserver = null;
    }
  });

  // Selector de filas y detalles en móvil
  function getKey(row: T, index: number): string {
    const rec = row as Record<string, unknown>;
    const k = rec[props.rowKey] ?? rec['.id'] ?? rec['id'];
    return k !== undefined && k !== null ? String(k) : String(index);
  }

  function getCellText(col: TableColumn<T> | TableColumn, row: T): string {
    const rec = row as Record<string, unknown>;
    const fmt = col.formatter as ((r: T) => string | number) | undefined;
    return String(fmt ? fmt(row) : (rec[col.key] ?? '—'));
  }

  function handleRowClick(row: T): void {
    emit('select-row', row);
  }

  const allRowKeys = computed<string[]>(() => props.rows.map((row, idx) => getKey(row, idx)));

  const isAllSelected = computed<boolean>(() => {
    if (!props.selectable || allRowKeys.value.length === 0) return false;
    return allRowKeys.value.every((k) => props.selectedKeys.includes(k));
  });

  function isRowSelected(key: string): boolean {
    return props.selectedKeys.includes(key);
  }

  function toggleRowSelection(key: string): void {
    if (props.selectedKeys.includes(key)) {
      emit(
        'update:selectedKeys',
        props.selectedKeys.filter((k) => k !== key),
      );
    } else {
      emit('update:selectedKeys', [...props.selectedKeys, key]);
    }
  }

  function toggleSelectAll(): void {
    if (isAllSelected.value) {
      emit('update:selectedKeys', []);
    } else {
      emit('update:selectedKeys', [...allRowKeys.value]);
    }
  }

  function toggleDetails(key: string): void {
    if (expandedRowKeys.value.has(key)) {
      expandedRowKeys.value.delete(key);
    } else {
      expandedRowKeys.value.add(key);
    }
  }

  function isRosTruthy(val: unknown): boolean {
    return val === true || val === 'true' || val === 'yes';
  }

  // Banderas / Flags nativas RouterOS ([D], [X], [I], [R])
  function getRowFlags(row: T): TableRowFlags {
    const rec = row as Record<string, unknown>;
    const flags = rec.flags as TableRowFlags | undefined;
    if (flags) return flags;

    return {
      dynamic: isRosTruthy(rec.dynamic) || isRosTruthy(rec['.dynamic']),
      disabled: isRosTruthy(rec.disabled) || isRosTruthy(rec['.disabled']),
      invalid: isRosTruthy(rec.invalid) || isRosTruthy(rec['.invalid']),
      invalidReason: String(rec.invalidReason || rec['comment'] || ''),
      running: isRosTruthy(rec.running) || isRosTruthy(rec.is_reachable),
    };
  }

  // Reordenamiento por Teclado (Alt + Arriba / Alt + Abajo) y Drag & Drop
  let draggedIndex: number | null = null;

  function moveRow(index: number, direction: 'up' | 'down'): void {
    const targetIndex = direction === 'up' ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= props.rows.length) return;

    emit('reorder', {
      fromIndex: index,
      toIndex: targetIndex,
      row: props.rows[index],
    });
  }

  function handleRowKeydown(index: number, e: KeyboardEvent): void {
    if (!props.sortableRows || !e.altKey) return;
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      moveRow(index, 'up');
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      moveRow(index, 'down');
    }
  }

  function handleDragStart(index: number, e: DragEvent): void {
    draggedIndex = index;
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = 'move';
    }
  }

  function handleDrop(targetIndex: number, e: DragEvent): void {
    e.preventDefault();
    if (draggedIndex !== null && draggedIndex !== targetIndex) {
      emit('reorder', {
        fromIndex: draggedIndex,
        toIndex: targetIndex,
        row: props.rows[draggedIndex],
      });
    }
    draggedIndex = null;
  }
</script>

<template>
  <div class="rg-table-wrapper" :class="`rg-density-${themeStore.effectiveTableDensity}`">
    <!-- Barra Superior: Conmutador de Densidad y Total -->
    <header class="rg-table-toolbar">
      <div class="rg-table-toolbar__title">
        <span class="rg-table-counter"
          >{{ totalRows }} {{ t('data_table.resources_count', 'recursos') }}</span
        >
      </div>
      <div class="rg-table-toolbar__actions">
        <button
          type="button"
          class="rg-density-toggle"
          :aria-label="`${densityVisibleLabel} — ${t('data_table.toggle_density', 'Cambiar densidad de tabla')}`"
          @click="themeStore.toggleTableDensity()"
        >
          <span v-if="themeStore.effectiveTableDensity === 'compact'" aria-hidden="true"
            >≡ {{ t('data_table.density_compact', 'Compacta (32px)') }}</span
          >
          <span v-else aria-hidden="true"
            >☰ {{ t('data_table.density_comfortable', 'Cómoda (44px)') }}</span
          >
        </button>
      </div>
    </header>

    <!-- Contenedor con Scroll Virtual y Container Queries -->
    <div
      ref="scrollContainerRef"
      class="rg-table-scroll table-wrapper"
      role="region"
      tabindex="0"
      :aria-label="ariaLabel"
      @scroll.passive="handleScroll"
    >
      <table class="rg-table" role="table">
        <caption class="sr-only">
          {{
            caption
          }}
        </caption>
        <thead>
          <tr>
            <th v-if="selectable" class="col-select" scope="col">
              <input
                type="checkbox"
                class="rg-checkbox-select-all"
                :checked="isAllSelected"
                :aria-label="t('data_table.select_all', 'Seleccionar todas las filas')"
                @change="toggleSelectAll"
              />
            </th>
            <th
              v-if="sortableRows"
              class="col-drag"
              scope="col"
              :aria-label="t('data_table.order_col', 'Orden')"
            >
              #
            </th>
            <th
              class="col-flags"
              scope="col"
              :aria-label="t('data_table.flags_col', 'Banderas MikroTik')"
            >
              Flags
            </th>
            <th
              v-for="col in dataColumns"
              :key="col.key"
              scope="col"
              :class="{
                'num-col': col.align === 'right',
                'col-sortable': col.sortable,
              }"
              :style="{ width: col.width, textAlign: col.align || 'left' }"
              :aria-sort="col.sortable ? (sortKey === col.key ? sortDirection : 'none') : undefined"
            >
              <button
                v-if="col.sortable"
                type="button"
                class="rg-sort-btn"
                @click="toggleColumnSort(col)"
              >
                <span>{{ col.label }}</span>
                <span class="rg-sort-indicator" aria-hidden="true">{{
                  sortKey === col.key
                    ? sortDirection === 'ascending'
                      ? '▲'
                      : sortDirection === 'descending'
                        ? '▼'
                        : '⇅'
                    : '⇅'
                }}</span>
              </button>
              <template v-else>{{ col.label }}</template>
            </th>
            <th v-if="$slots.actions" class="col-custom-actions" scope="col">
              {{ t('data_table.actions_col', 'Acciones') }}
            </th>
            <th
              v-if="themeStore.effectiveTableDensity === 'comfortable'"
              class="col-actions"
              scope="col"
            >
              {{ t('data_table.details_col', 'Detalles') }}
            </th>
          </tr>
        </thead>
        <tbody>
          <!-- Espaciador Virtual Superior -->
          <tr
            v-if="topSpacerHeight > 0"
            :style="{ height: `${topSpacerHeight}px` }"
            aria-hidden="true"
          >
            <td :colspan="totalVisibleColumns"></td>
          </tr>

          <!-- Filas Visibles -->
          <template v-for="(row, idx) in visibleRows" :key="getKey(row, visibleRange.start + idx)">
            <tr
              class="rg-table-row"
              :class="{
                'rg-row--active': selectedKey === getKey(row, visibleRange.start + idx),
                'rg-row--disabled': getRowFlags(row).disabled,
              }"
              :tabindex="sortableRows ? 0 : undefined"
              :draggable="sortableRows"
              @click="handleRowClick(row)"
              @keydown="handleRowKeydown(visibleRange.start + idx, $event)"
              @dragstart="handleDragStart(visibleRange.start + idx, $event)"
              @dragover.prevent
              @drop="handleDrop(visibleRange.start + idx, $event)"
            >
              <!-- Casilla de Selección Múltiple (Spec 54 — 27.16.5) -->
              <td v-if="selectable" class="col-select" @click.stop>
                <input
                  type="checkbox"
                  class="rg-checkbox-row"
                  :checked="isRowSelected(getKey(row, visibleRange.start + idx))"
                  :aria-label="`${t('data_table.select_row', 'Seleccionar fila')} ${getKey(row, visibleRange.start + idx)}`"
                  @change="toggleRowSelection(getKey(row, visibleRange.start + idx))"
                />
              </td>

              <!-- Drag / Reorder Controls -->
              <td v-if="sortableRows" class="col-drag" @click.stop>
                <div class="drag-controls">
                  <button
                    type="button"
                    class="btn-arrow"
                    :aria-label="t('data_table.move_row_up', { row: visibleRange.start + idx + 1 })"
                    :disabled="visibleRange.start + idx === 0"
                    @click="moveRow(visibleRange.start + idx, 'up')"
                  >
                    ▲
                  </button>
                  <button
                    type="button"
                    class="btn-arrow"
                    :aria-label="
                      t('data_table.move_row_down', { row: visibleRange.start + idx + 1 })
                    "
                    :disabled="visibleRange.start + idx === totalRows - 1"
                    @click="moveRow(visibleRange.start + idx, 'down')"
                  >
                    ▼
                  </button>
                </div>
              </td>

              <!-- Flags MikroTik -->
              <td class="col-flags">
                <div class="flags-container">
                  <span v-if="getRowFlags(row).dynamic" class="rg-flag rg-flag--d" title="Dynamic"
                    >[D]</span
                  >
                  <span v-if="getRowFlags(row).disabled" class="rg-flag rg-flag--x" title="Disabled"
                    >[X]</span
                  >
                  <span
                    v-if="getRowFlags(row).invalid"
                    class="rg-flag rg-flag--i"
                    :title="
                      getRowFlags(row).invalidReason ||
                      t('data_table.invalid_rule', 'Regla Inválida')
                    "
                    >[I]</span
                  >
                  <span v-if="getRowFlags(row).running" class="rg-flag rg-flag--r" title="Running"
                    >[R]</span
                  >
                </div>
              </td>

              <!-- Celdas de Datos -->
              <td
                v-for="col in dataColumns"
                :key="col.key"
                class="rg-data"
                :class="{ 'num-col': col.align === 'right' }"
                :data-label="col.label"
                :title="getCellText(col, row)"
                :style="{ textAlign: col.align || 'left' }"
              >
                {{ getCellText(col, row) }}
              </td>

              <!-- Acciones Personalizadas -->
              <td v-if="$slots.actions" class="col-custom-actions" @click.stop>
                <slot name="actions" :row="row" />
              </td>

              <!-- Botón Móvil: Ver Detalles -->
              <td
                v-if="themeStore.effectiveTableDensity === 'comfortable'"
                class="col-actions"
                @click.stop
              >
                <button
                  type="button"
                  class="btn-details-toggle"
                  :aria-expanded="expandedRowKeys.has(getKey(row, visibleRange.start + idx))"
                  :aria-label="
                    expandedRowKeys.has(getKey(row, visibleRange.start + idx))
                      ? `${t('data_table.hide_details', 'Ocultar')} ${t('data_table.details_col', 'Detalles')}`
                      : `${t('data_table.show_details', '+ Ver')} ${t('data_table.details_col', 'Detalles')}`
                  "
                  @click="toggleDetails(getKey(row, visibleRange.start + idx))"
                >
                  {{
                    expandedRowKeys.has(getKey(row, visibleRange.start + idx))
                      ? t('data_table.hide_details', 'Ocultar')
                      : t('data_table.show_details', '+ Ver')
                  }}
                </button>
              </td>
            </tr>

            <!-- Fila Expandida de Detalles Secundarios (Móvil) -->
            <tr
              v-if="expandedRowKeys.has(getKey(row, visibleRange.start + idx))"
              class="rg-row-details"
            >
              <td :colspan="totalVisibleColumns">
                <dl class="details-grid">
                  <template v-for="col in dataColumns" :key="col.key">
                    <dt>{{ col.label }}:</dt>
                    <dd class="rg-data">
                      {{ getCellText(col, row) }}
                    </dd>
                  </template>
                </dl>
              </td>
            </tr>
          </template>

          <!-- Espaciador Virtual Inferior -->
          <tr
            v-if="bottomSpacerHeight > 0"
            :style="{ height: `${bottomSpacerHeight}px` }"
            aria-hidden="true"
          >
            <td :colspan="totalVisibleColumns"></td>
          </tr>
        </tbody>
      </table>

      <!-- Refactoring UI: Empty State Táctico ("Empty states come first") -->
      <div v-if="totalRows === 0" class="rg-table-empty" role="status" aria-live="polite">
        <slot name="empty">
          <span class="rg-table-empty__icon" aria-hidden="true">📭</span>
          <p class="rg-table-empty__text">{{ emptyMessage }}</p>
        </slot>
      </div>
    </div>
  </div>
</template>

<style scoped>
  .rg-table-wrapper {
    display: flex;
    flex-direction: column;
    min-width: 0;
    width: 100%;
    max-width: 100%;
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-panel);
    border-radius: var(--rg-radius-lg, 8px);
    box-shadow: var(--rg-inset-highlight);
    overflow: hidden;
  }

  .rg-table-toolbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--rg-space-2, 8px);
    padding: var(--rg-space-2, 8px) var(--rg-space-3, 12px);
    background: var(--rg-bg-elevated);
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .rg-table-counter {
    font-size: var(--rg-text-xs, 0.75rem);
    color: var(--rg-text-muted);
    font-family: var(--rg-font-mono);
  }

  .rg-density-toggle {
    background: transparent;
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-text-secondary);
    font-size: var(--rg-text-xs, 0.75rem);
    padding: 4px 8px;
    border-radius: var(--rg-radius-sm, 4px);
    cursor: pointer;
  }

  .rg-density-toggle:hover {
    border-color: var(--rg-accent-cyan);
    color: var(--rg-accent-cyan);
  }

  .rg-sort-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: transparent;
    border: none;
    color: inherit;
    font: inherit;
    font-weight: inherit;
    padding: 0;
    cursor: pointer;
  }

  .rg-sort-btn:hover {
    color: var(--rg-accent-cyan);
  }

  .rg-sort-indicator {
    font-size: 0.7em;
    opacity: 0.8;
  }

  .rg-table-scroll {
    width: 100%;
    max-width: 100%;
    max-height: 520px;
    overflow: auto;
    position: relative;
    container-type: inline-size;
    overscroll-behavior: contain;
    -webkit-overflow-scrolling: touch;
  }

  .rg-table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--rg-text-sm, 0.8125rem);
  }

  thead th:not(.col-custom-actions),
  td.rg-data {
    width: 1%;
    max-width: 210px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .num-col {
    font-variant-numeric: tabular-nums lining-nums;
  }

  /* Densidad Compacta (32px WinBox) */
  .rg-density-compact th,
  .rg-density-compact td {
    height: 32px;
    padding: 2px 6px;
    border-right: 1px solid var(--rg-border-grid);
    border-bottom: 1px solid var(--rg-border-grid);
  }

  /* Densidad Cómoda (44px Táctil) */
  .rg-density-comfortable th,
  .rg-density-comfortable td {
    height: 44px;
    padding: 6px 10px;
    border-bottom: 1px solid var(--rg-border-grid);
  }

  thead th {
    position: sticky;
    top: 0;
    background: var(--rg-bg-elevated);
    color: var(--rg-text-secondary);
    font-weight: 600;
    font-size: var(--rg-text-xs, 0.75rem);
    text-align: left;
    white-space: nowrap;
    z-index: 10;
    user-select: none;
  }

  .rg-table-row {
    cursor: pointer;
    transition: background-color 0.15s ease;
  }

  .rg-table-row:hover {
    background-color: var(--rg-bg-elevated);
  }

  .col-flags {
    width: 1%;
    min-width: 34px;
    white-space: nowrap;
    text-align: center;
  }

  .flags-container {
    display: flex;
    gap: 2px;
    justify-content: center;
  }

  .col-drag {
    width: 36px;
    text-align: center;
  }

  .drag-controls {
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .btn-arrow {
    background: transparent;
    border: none;
    color: var(--rg-text-muted);
    font-size: 8px;
    cursor: pointer;
    line-height: 1;
  }

  .btn-arrow:hover:not(:disabled) {
    color: var(--rg-accent-cyan);
  }

  .btn-details-toggle {
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-accent-cyan);
    padding: 4px 8px;
    border-radius: var(--rg-radius-sm, 4px);
    font-size: var(--rg-text-2xs, 0.6875rem);
    cursor: pointer;
  }

  .col-custom-actions {
    white-space: nowrap;
    text-align: right;
    position: sticky;
    right: 0;
    background: var(--rg-bg-surface);
    box-shadow: -4px 0 8px rgba(0, 0, 0, 0.2);
    z-index: 5;
  }

  thead th.col-custom-actions {
    background: var(--rg-bg-elevated);
    z-index: 12;
  }

  .rg-table-row:hover td.col-custom-actions {
    background: var(--rg-bg-elevated);
  }

  .col-custom-actions :deep(.row-actions),
  .col-custom-actions :deep(.row-actions-group) {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
  }

  .col-custom-actions :deep(.btn-table-action),
  .col-custom-actions :deep(.btn-row-action),
  .col-custom-actions :deep(.btn-icon) {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    background: var(--rg-btn-action-bg, #1e293b);
    border: 1px solid var(--rg-btn-action-border, #334155);
    border-radius: var(--rg-radius-sm, 4px);
    color: var(--rg-btn-action-fg, #cbd5e1);
    font-size: 0.75rem;
    font-weight: 500;
    padding: 3px 8px;
    cursor: pointer;
    transition: all 0.15s ease;
    line-height: 1.2;
  }

  .col-custom-actions :deep(.btn-table-action:hover),
  .col-custom-actions :deep(.btn-row-action:hover),
  .col-custom-actions :deep(.btn-icon:hover) {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.12);
    box-shadow: 0 0 8px rgba(34, 211, 238, 0.15);
  }

  .col-custom-actions :deep(.btn-table-action--delete),
  .col-custom-actions :deep(.btn-table-action--danger),
  .col-custom-actions :deep(.btn-row-action--danger),
  .col-custom-actions :deep(.btn-danger) {
    border-color: var(--rg-btn-action-danger-border, rgba(239, 68, 68, 0.45));
    color: var(--rg-btn-action-danger-fg, #fca5a5);
  }

  .col-custom-actions :deep(.btn-table-action--delete:hover),
  .col-custom-actions :deep(.btn-table-action--danger:hover),
  .col-custom-actions :deep(.btn-row-action--danger:hover),
  .col-custom-actions :deep(.btn-danger:hover) {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }

  .rg-row-details td {
    background: var(--rg-bg-canvas);
    padding: var(--rg-space-3, 12px);
  }

  /* Refactoring UI: Demote labels (<dt>) so values (<dd>) stand out */
  .details-grid {
    display: grid;
    grid-template-columns: 140px 1fr;
    row-gap: 6px;
    align-items: baseline;
    font-size: var(--rg-text-xs, 0.75rem);
  }

  .details-grid dt {
    font-size: var(--rg-text-2xs, 0.6875rem);
    font-weight: 600;
    color: var(--rg-text-muted);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .details-grid dd {
    font-size: var(--rg-text-xs, 0.75rem);
    font-weight: 600;
    color: var(--rg-text-primary);
    word-break: break-word;
  }

  @container (max-width: 480px) {
    .details-grid {
      grid-template-columns: 1fr;
      row-gap: 4px;
    }

    .details-grid dd {
      margin-bottom: 6px;
    }
  }

  @media (max-width: 480px) {
    .details-grid {
      grid-template-columns: 1fr;
      row-gap: 4px;
    }

    .details-grid dd {
      margin-bottom: 6px;
    }
  }

  .rg-table-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--rg-space-2, 8px);
    padding: var(--rg-space-8, 32px) var(--rg-space-4, 16px);
    text-align: center;
    color: var(--rg-text-muted);
    background: var(--rg-bg-surface);
  }

  .rg-table-empty__icon {
    font-size: var(--rg-text-xl, 1.5rem);
    opacity: 0.65;
    line-height: 1;
  }

  .rg-table-empty__text {
    font-size: var(--rg-text-sm, 0.8125rem);
    color: var(--rg-text-secondary);
    max-width: 55ch;
    margin: 0;
  }

  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    border: 0;
  }
</style>
