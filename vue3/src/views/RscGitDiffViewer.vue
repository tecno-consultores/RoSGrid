<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection */
  import type { WebFigDynamic } from '@/types';
  import {
    ref,
    computed,
    nextTick,
    onMounted,
    onActivated,
    onDeactivated,
    onUnmounted,
    watch,
  } from 'vue';
  import { useRoute } from 'vue-router';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { http } from '@/api/httpClient';
  import type { BackupItem } from '@/types';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  interface DiffLine {
    type: 'same' | 'added' | 'removed';
    lineOld?: number;
    lineNew?: number;
    text: string;
  }

  const route = useRoute();
  const inventoryStore = useInventoryStore();
  const selectedRouterId = ref<string>('');
  const routerId = computed(() => {
    return (
      (route.params.routerId as string) ||
      selectedRouterId.value ||
      inventoryStore.routers[0]?.id ||
      ''
    );
  });

  const loading = ref(false);
  const diffLoading = ref(false);
  const error = ref<string | null>(null);
  const backups = ref<BackupItem[]>([]);
  const selectedBaseId = ref<string>('');
  const selectedTargetId = ref<string>('LIVE');
  const viewMode = ref<'split' | 'unified'>('split');
  const currentDiffIndex = ref(0);
  const creatingBackup = ref(false);
  const backupSuccessMsg = ref<string | null>(null);

  interface BatchBackupRouterResultItem {
    router_id: string;
    display_name: string;
    ip_address?: string | null;
    status: 'CREATED' | 'IDENTICAL_SKIPPED_DEDUPLICATED' | 'FAILED' | string;
    backup_id?: string | null;
    rsc_sha256_hash?: string | null;
    message: string;
  }

  interface BatchBackupTriggerResponseData {
    total_requested: number;
    created_count: number;
    deduplicated_count: number;
    failed_count: number;
    results: BatchBackupRouterResultItem[];
  }

  const isBatchModalOpen = ref(false);
  const isBatchRunning = ref(false);
  const batchSearchQuery = ref('');
  const selectedBatchRouterIds = ref<string[]>([]);
  const batchResults = ref<BatchBackupTriggerResponseData | null>(null);

  const filteredBatchRouters = computed(() => {
    const q = batchSearchQuery.value.trim().toLowerCase();
    if (!q) return inventoryStore.routers;
    return inventoryStore.routers.filter(
      (r) =>
        r.display_name.toLowerCase().includes(q) ||
        (r.ip_address && r.ip_address.toLowerCase().includes(q)),
    );
  });

  function isRouterOnline(r: {
    is_reachable?: boolean;
    operational_status?: string;
    is_online?: boolean;
  }): boolean {
    if (r.is_online !== undefined) return r.is_online;
    if (r.operational_status) return r.operational_status === 'ONLINE';
    return r.is_reachable !== false;
  }

  function openBatchBackupModal() {
    batchResults.value = null;
    batchSearchQuery.value = '';
    const onlineIds = inventoryStore.routers.filter((r) => isRouterOnline(r)).map((r) => r.id);
    selectedBatchRouterIds.value =
      onlineIds.length > 0 ? onlineIds : inventoryStore.routers.map((r) => r.id);
    isBatchModalOpen.value = true;
  }

  function selectAllBatchRouters() {
    selectedBatchRouterIds.value = filteredBatchRouters.value.map((r) => r.id);
  }

  function selectOnlineBatchRouters() {
    selectedBatchRouterIds.value = filteredBatchRouters.value
      .filter((r) => isRouterOnline(r))
      .map((r) => r.id);
  }

  function clearBatchRouters() {
    selectedBatchRouterIds.value = [];
  }

  async function executeBatchBackup() {
    if (selectedBatchRouterIds.value.length === 0) return;
    isBatchRunning.value = true;
    error.value = null;
    try {
      const res = await http.post<BatchBackupTriggerResponseData>('/api/v1/backups/batch-trigger', {
        router_ids: selectedBatchRouterIds.value,
      });
      batchResults.value = res.data;
      backupSuccessMsg.value = `Respaldo múltiple completado: ${res.data.created_count} nuevos, ${res.data.deduplicated_count} sin cambios (deduplicados), ${res.data.failed_count} fallidos.`;
      if (routerId.value && selectedBatchRouterIds.value.includes(routerId.value)) {
        await loadBackups();
      }
    } catch (err: unknown) {
      const e = err as { detail?: string; message?: string };
      error.value = e.detail || e.message || 'Error al ejecutar el respaldo múltiple de equipos.';
    } finally {
      isBatchRunning.value = false;
    }
  }

  // Contenido de los scripts para el comparador
  const baseContent = ref<string>('');
  const targetContent = ref<string>('');
  const unifiedDiffText = ref<string>('');

  async function loadBackups() {
    if (!routerId.value) return;
    loading.value = true;
    error.value = null;
    try {
      const res = await http.get<{ items?: WebFigDynamic[] }>(
        `/api/v1/routers/${routerId.value}/backups`,
      );
      const raw = res.data?.items || [];
      backups.value = raw.map((b: WebFigDynamic) => ({
        id: String(b.id || ''),
        router_id: String(b.router_id || routerId.value),
        filename: String(b.filename || `rosgrid-bk-${String(b.id || '').slice(0, 8)}.rsc`),
        ros_version_at_backup: String(b.ros_version_at_backup || 'v7'),
        sha256_hash: String(b.rsc_sha256_hash || b.sha256_hash || ''),
        lines_added: Number(b.diff_lines_added ?? b.lines_added ?? 0),
        lines_removed: Number(b.diff_lines_removed ?? b.lines_removed ?? 0),
        size_bytes: Number(b.rsc_size_bytes ?? b.size_bytes ?? 0),
        created_at: String(b.created_at || ''),
        has_binary_backup: Boolean(b.has_binary_backup),
      }));
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      error.value = e.detail || e.message || 'Error al cargar respaldos del router.';
      backups.value = [];
    } finally {
      loading.value = false;
      if (backups.value.length === 0) {
        selectedBaseId.value = '';
      } else if (
        !selectedBaseId.value ||
        !backups.value.some((b) => b.id === selectedBaseId.value)
      ) {
        selectedBaseId.value = backups.value[0].id;
      }
      compareDiff();
    }
  }

  async function createManualBackup() {
    creatingBackup.value = true;
    backupSuccessMsg.value = null;
    error.value = null;
    try {
      const res = await http.post<{ status?: string; message?: string }>(
        `/api/v1/routers/${routerId.value}/backups/trigger`,
      );
      if (res.data?.status === 'IDENTICAL_SKIPPED_DEDUPLICATED') {
        backupSuccessMsg.value =
          'ℹ️ Configuración idéntica al último respaldo. Se aplicó deduplicación inteligente (sin almacenamiento redundante).';
      } else {
        backupSuccessMsg.value =
          '✅ Nuevo punto de respaldo generado y cifrado exitosamente en la bóveda.';
      }
      await loadBackups();
    } catch (err: unknown) {
      const e = err as {
        detail?: string;
        response?: { data?: { detail?: string } };
        message?: string;
      };
      error.value =
        e.detail ||
        e.response?.data?.detail ||
        e.message ||
        'Error al solicitar generación de respaldo en el router.';
    } finally {
      creatingBackup.value = false;
      setManagedTimeout(() => {
        backupSuccessMsg.value = null;
      }, 5000);
    }
  }

  async function compareDiff() {
    diffLoading.value = true;
    currentDiffIndex.value = 0;
    try {
      if (backups.value.length === 0 || !selectedBaseId.value) {
        baseContent.value = '';
        targetContent.value = '';
        unifiedDiffText.value = '';
        return;
      }
      const targetParam = selectedTargetId.value || 'LIVE';
      const q = new URLSearchParams({
        base_backup_id: selectedBaseId.value,
        target_backup_id: targetParam,
      });
      const res = await http.get<{
        base_content?: string;
        target_content?: string;
        unified_diff_text?: string;
      }>(`/api/v1/routers/${routerId.value}/backups/diff?${q.toString()}`);
      if (res.data) {
        baseContent.value = res.data.base_content || '';
        targetContent.value = res.data.target_content || '';
        unifiedDiffText.value = res.data.unified_diff_text || '';
      }
    } catch {
      baseContent.value = '';
      targetContent.value = '';
      unifiedDiffText.value = '';
    } finally {
      diffLoading.value = false;
    }
  }

  function readAsciiDigitsEnd(str: string, start: number): number {
    let i = start;
    while (i < str.length) {
      const code = str.charCodeAt(i);
      if (code < 48 || code > 57) break;
      i++;
    }
    return i;
  }

  function parseHunkCoordinate(
    raw: string,
    start: number,
    sign: '-' | '+',
  ): { value: number; nextIndex: number } | null {
    if (!raw.startsWith(sign, start)) return null;
    const numStart = start + 1;
    const numEnd = readAsciiDigitsEnd(raw, numStart);
    if (numEnd === numStart) return null;
    const value = Number(raw.slice(numStart, numEnd));
    if (!raw.startsWith(',', numEnd)) {
      return { value, nextIndex: numEnd };
    }
    const countEnd = readAsciiDigitsEnd(raw, numEnd + 1);
    if (countEnd === numEnd + 1) return null;
    return { value, nextIndex: countEnd };
  }

  function parseUnifiedHunkHeader(raw: string): { lineOld: number; lineNew: number } | null {
    if (!raw.startsWith('@@ ')) return null;
    const oldCoord = parseHunkCoordinate(raw, 3, '-');
    if (!oldCoord || !raw.startsWith(' ', oldCoord.nextIndex)) return null;
    const newCoord = parseHunkCoordinate(raw, oldCoord.nextIndex + 1, '+');
    if (!newCoord || !raw.startsWith(' @@', newCoord.nextIndex)) return null;
    return { lineOld: oldCoord.value, lineNew: newCoord.value };
  }

  function isDiffFileHeader(raw: string): boolean {
    return raw.startsWith('--- ') || raw.startsWith('+++ ');
  }

  function buildUnifiedBodyLine(raw: string, lineOld: number, lineNew: number): DiffLine {
    if (raw.startsWith('-')) {
      return { type: 'removed', lineOld, text: raw.slice(1) };
    }
    if (raw.startsWith('+')) {
      return { type: 'added', lineNew, text: raw.slice(1) };
    }
    const text = raw.startsWith(' ') ? raw.slice(1) : raw;
    return { type: 'same', lineOld, lineNew, text };
  }

  function parseUnifiedDiff(diffText: string): DiffLine[] {
    const parsed: DiffLine[] = [];
    let lineOld = 1;
    let lineNew = 1;
    for (const raw of diffText.split('\n')) {
      if (isDiffFileHeader(raw)) continue;
      if (raw.startsWith('@@')) {
        const coords = parseUnifiedHunkHeader(raw);
        lineOld = coords?.lineOld ?? lineOld;
        lineNew = coords?.lineNew ?? lineNew;
        continue;
      }
      if (raw.length === 0 && parsed.length === 0) continue;
      const item = buildUnifiedBodyLine(raw, lineOld, lineNew);
      if (item.lineOld !== undefined) lineOld++;
      if (item.lineNew !== undefined) lineNew++;
      parsed.push(item);
    }
    return parsed;
  }

  function buildLcsTable(oldSlice: string[], newSlice: string[]): number[][] {
    const rows = oldSlice.length;
    const cols = newSlice.length;
    const makeZeroRow = () => new Array<number>(cols + 1).fill(0);
    const dp: number[][] = Array.from({ length: rows + 1 }, makeZeroRow);
    for (let i = rows - 1; i >= 0; i--) {
      for (let j = cols - 1; j >= 0; j--) {
        if (oldSlice[i] === newSlice[j]) {
          dp[i][j] = dp[i + 1][j + 1] + 1;
        } else {
          dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
        }
      }
    }
    return dp;
  }

  function computeMyersLcsDiff(oldLines: string[], newLines: string[]): DiffLine[] {
    const result: DiffLine[] = [];
    let prefix = 0;
    const minLen = Math.min(oldLines.length, newLines.length);
    while (prefix < minLen && oldLines[prefix] === newLines[prefix]) {
      const lineNum = prefix + 1;
      result.push({ type: 'same', lineOld: lineNum, lineNew: lineNum, text: oldLines[prefix] });
      prefix++;
    }
    let oldEnd = oldLines.length - 1;
    let newEnd = newLines.length - 1;
    while (oldEnd >= prefix && newEnd >= prefix && oldLines[oldEnd] === newLines[newEnd]) {
      oldEnd--;
      newEnd--;
    }
    const oldMid = oldLines.slice(prefix, oldEnd + 1);
    const newMid = newLines.slice(prefix, newEnd + 1);
    const dp = buildLcsTable(oldMid, newMid);
    let i = 0;
    let j = 0;
    let lineOld = prefix + 1;
    let lineNew = prefix + 1;
    while (i < oldMid.length && j < newMid.length) {
      if (oldMid[i] === newMid[j]) {
        result.push({ type: 'same', lineOld: lineOld++, lineNew: lineNew++, text: oldMid[i] });
        i++;
        j++;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) {
        result.push({ type: 'removed', lineOld: lineOld++, text: oldMid[i++] });
      } else {
        result.push({ type: 'added', lineNew: lineNew++, text: newMid[j++] });
      }
    }
    while (i < oldMid.length) {
      result.push({ type: 'removed', lineOld: lineOld++, text: oldMid[i++] });
    }
    while (j < newMid.length) {
      result.push({ type: 'added', lineNew: lineNew++, text: newMid[j++] });
    }
    for (let s = oldEnd + 1; s < oldLines.length; s++) {
      const suffixLineNew = s - oldLines.length + newLines.length + 1;
      result.push({ type: 'same', lineOld: s + 1, lineNew: suffixLineNew, text: oldLines[s] });
    }
    return result;
  }

  // Algoritmo de diff línea a línea (preferencia a unified_diff_text del backend o Myers/LCS)
  const diffLines = computed<DiffLine[]>(() => {
    const rawUnified = unifiedDiffText.value.trim();
    if (rawUnified.length > 0 && /(?:^|\n)(?:@@|\+|-)/.test(rawUnified)) {
      const parsed = parseUnifiedDiff(unifiedDiffText.value);
      if (parsed.length > 0) return parsed;
    }
    if (!baseContent.value && !targetContent.value) return [];
    return computeMyersLcsDiff(baseContent.value.split('\n'), targetContent.value.split('\n'));
  });

  const diffSummary = computed(() => {
    const added = diffLines.value.filter((l) => l.type === 'added').length;
    const removed = diffLines.value.filter((l) => l.type === 'removed').length;
    return { added, removed };
  });

  // Split lines para vista lado a lado
  const splitRows = computed(() => {
    const rows: {
      oldLine?: number;
      oldText?: string;
      oldType?: 'same' | 'removed';
      newLine?: number;
      newText?: string;
      newType?: 'same' | 'added';
    }[] = [];

    const lines = diffLines.value;
    for (let k = 0; k < lines.length; k++) {
      const item = lines[k];
      if (item.type === 'same') {
        rows.push({
          oldLine: item.lineOld,
          oldText: item.text,
          oldType: 'same',
          newLine: item.lineNew,
          newText: item.text,
          newType: 'same',
        });
      } else if (item.type === 'removed') {
        // Verifica si la siguiente es added
        const next = lines[k + 1];
        if (next && next.type === 'added') {
          rows.push({
            oldLine: item.lineOld,
            oldText: item.text,
            oldType: 'removed',
            newLine: next.lineNew,
            newText: next.text,
            newType: 'added',
          });
          k++;
        } else {
          rows.push({
            oldLine: item.lineOld,
            oldText: item.text,
            oldType: 'removed',
          });
        }
      } else if (item.type === 'added') {
        rows.push({
          newLine: item.lineNew,
          newText: item.text,
          newType: 'added',
        });
      }
    }
    return rows;
  });

  const diffChangeLineIndices = computed<number[]>(() => {
    return diffLines.value.reduce<number[]>((acc, line, idx) => {
      if (line.type !== 'same') acc.push(idx);
      return acc;
    }, []);
  });

  const splitChangeRowIndices = computed<number[]>(() => {
    return splitRows.value.reduce<number[]>((acc, row, idx) => {
      if (row.oldType === 'removed' || row.newType === 'added') acc.push(idx);
      return acc;
    }, []);
  });

  const activeUnifiedLineIdx = computed<number>(() => {
    if (diffChangeLineIndices.value.length === 0) return -1;
    const bounded = Math.min(currentDiffIndex.value, diffChangeLineIndices.value.length - 1);
    return diffChangeLineIndices.value[bounded] ?? -1;
  });

  const activeSplitRowIdx = computed<number>(() => {
    if (splitChangeRowIndices.value.length === 0) return -1;
    const bounded = Math.min(currentDiffIndex.value, splitChangeRowIndices.value.length - 1);
    return splitChangeRowIndices.value[bounded] ?? -1;
  });

  function scrollActiveDiffIntoView() {
    if (typeof document === 'undefined') return;
    const activeRow = document.querySelector('.diff-row--active');
    if (activeRow && typeof activeRow.scrollIntoView === 'function') {
      activeRow.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
  }

  // Atajos de teclado para navegación rápida de diffs (n: next, p: prev)
  function handleKeydown(e: KeyboardEvent) {
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
    if (e.key === 'n') {
      nextDiff();
    } else if (e.key === 'p') {
      prevDiff();
    }
  }

  function nextDiff() {
    const isSplit = viewMode.value === 'split';
    const indices = isSplit ? splitChangeRowIndices.value : diffChangeLineIndices.value;
    const total = indices.length;
    if (total === 0) return;
    currentDiffIndex.value = Math.min(total - 1, currentDiffIndex.value + 1);
    void nextTick(scrollActiveDiffIntoView);
  }

  function prevDiff() {
    if (currentDiffIndex.value > 0) {
      currentDiffIndex.value--;
      void nextTick(scrollActiveDiffIntoView);
    }
  }

  function selectCardAsBase(id: string) {
    selectedBaseId.value = id;
    compareDiff();
  }

  function selectCardAsTarget(id: string) {
    selectedTargetId.value = id;
    compareDiff();
  }

  async function downloadBackup(id: string, format: 'rsc' | 'backup') {
    const rid = routerId.value;
    const encodedId = encodeURIComponent(id);
    const endpoint = `/api/v1/routers/${rid}/backups/${encodedId}/download?format=${format}`;
    const filename = `rosgrid-backup-${rid.slice(0, 8)}-${id.slice(0, 8)}.${format}`;
    try {
      const res = await http.get<Blob>(endpoint, { responseType: 'blob' });
      const blob = res.data instanceof Blob ? res.data : new Blob([String(res.data ?? '')]);
      const objectUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objectUrl;
      a.download = filename;
      a.setAttribute('download', filename);
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setManagedTimeout(() => {
        URL.revokeObjectURL(objectUrl);
      }, 1000);
    } catch (err: unknown) {
      const e = err as { detail?: string; message?: string };
      error.value = e.detail || e.message || 'Error al descargar el respaldo seleccionado.';
    }
  }

  watch(
    () => routerId.value,
    (newVal) => {
      if (newVal) {
        selectedBaseId.value = '';
        selectedTargetId.value = 'LIVE';
        loadBackups();
      }
    },
  );

  let isUnmounted = false;
  let isKeyListenerAttached = false;
  let skipNextActivatedLoad = true;

  function attachKeyListener() {
    if (!isKeyListenerAttached && typeof window !== 'undefined') {
      window.addEventListener('keydown', handleKeydown);
      isKeyListenerAttached = true;
    }
  }

  function detachKeyListener() {
    if (isKeyListenerAttached && typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleKeydown);
      isKeyListenerAttached = false;
    }
  }

  onMounted(async () => {
    if (inventoryStore.routers.length === 0) {
      await inventoryStore.fetchRouters();
    }
    if (isUnmounted) return;
    if (!selectedRouterId.value && inventoryStore.routers.length > 0) {
      selectedRouterId.value = (route.params.routerId as string) || inventoryStore.routers[0].id;
    }
    if (routerId.value) {
      await loadBackups();
    }
    if (!isUnmounted) {
      attachKeyListener();
    }
  });

  onActivated(() => {
    attachKeyListener();
    if (skipNextActivatedLoad) {
      skipNextActivatedLoad = false;
      return;
    }
    if (routerId.value) {
      void loadBackups();
    }
  });

  onDeactivated(() => {
    detachKeyListener();
  });

  onUnmounted(() => {
    isUnmounted = true;
    detachKeyListener();
  });
</script>

<template>
  <div class="diff-view" role="region" aria-labelledby="diff-title">
    <!-- Cabecera de la vista -->
    <header class="diff-header">
      <div>
        <component
          :is="route.path.includes('/webfig/') ? 'h2' : 'h1'"
          id="diff-title"
          class="diff-title"
        >
          {{ t('backups_diff.title') }}
        </component>
        <p class="diff-subtitle">
          {{ t('backups_diff.subtitle') }}
        </p>
      </div>

      <div class="diff-header-actions">
        <label
          v-if="!route.params.routerId && inventoryStore.routers.length > 0"
          class="filter-label"
        >
          Router:
          <select
            v-model="selectedRouterId"
            class="form-select"
            aria-label="Seleccionar router para respaldos"
            @change="loadBackups"
          >
            <option v-for="r in inventoryStore.routers" :key="r.id" :value="r.id">
              {{ r.display_name }} ({{
                r.ip_address ||
                (r.api_base_url
                  ? r.api_base_url
                      .replace(/^https?:\/\//, '')
                      .split('/')[0]
                      .split(':')[0]
                  : '')
              }})
            </option>
          </select>
        </label>
        <button
          v-if="!route.params.routerId"
          id="btn-open-batch-backup"
          type="button"
          class="btn btn--secondary"
          :disabled="creatingBackup || isBatchRunning"
          @click="openBatchBackupModal"
        >
          📦 Respaldo Múltiple ({{ inventoryStore.routers.length }})
        </button>
        <button
          type="button"
          class="btn btn--primary"
          :disabled="creatingBackup || !routerId"
          @click="createManualBackup"
        >
          <span v-if="creatingBackup">{{ t('backups_diff.generating') }}</span>
          <span v-else>{{ t('backups_diff.btn_create_now') }}</span>
        </button>
      </div>
    </header>

    <!-- Alertas -->
    <div v-if="backupSuccessMsg" class="alert alert--success" role="status" aria-live="polite">
      ✅ {{ backupSuccessMsg }}
    </div>

    <div v-if="error" class="alert alert--error" role="alert">⚠️ {{ error }}</div>

    <!-- Contenido Principal: Dos Columnas (Lista de Backups + Comparador) -->
    <div class="diff-layout">
      <!-- Columna Izquierda: Línea de tiempo de 30 días -->
      <section class="backups-sidebar" aria-labelledby="sidebar-backups-title">
        <h2 id="sidebar-backups-title" class="sidebar-heading">
          {{ t('backups_diff.sidebar_title') }}
        </h2>

        <div v-if="loading" class="sidebar-loading">{{ t('backups_diff.loading_backups') }}</div>

        <div v-else-if="backups.length === 0" class="sidebar-empty">
          {{ t('backups_diff.empty_backups') }}
        </div>

        <ul v-else class="backups-list">
          <li
            v-for="b in backups"
            :key="b.id"
            class="backup-card"
            :class="{
              'backup-card--selected': selectedBaseId === b.id,
              'backup-card--target': selectedTargetId === b.id,
            }"
            tabindex="0"
            role="button"
            :aria-label="`Seleccionar respaldo ${new Date(b.created_at).toLocaleString()} como base`"
            @click="selectCardAsBase(b.id)"
            @keydown.enter="selectCardAsBase(b.id)"
            @keydown.space.prevent="selectCardAsBase(b.id)"
          >
            <div class="backup-card-top">
              <span class="backup-date">
                {{ new Date(b.created_at).toLocaleString() }}
              </span>
              <div class="backup-top-badges">
                <span v-if="selectedBaseId === b.id" class="badge-pill badge-pill--base">{{
                  t('backups_diff.badge_base')
                }}</span>
                <span v-if="selectedTargetId === b.id" class="badge-pill badge-pill--target">{{
                  t('backups_diff.badge_target')
                }}</span>
                <span class="ros-tag">v{{ b.ros_version_at_backup }}</span>
              </div>
            </div>

            <div class="backup-hash" :title="b.sha256_hash">
              SHA: {{ b.sha256_hash ? b.sha256_hash.slice(0, 14) : '—' }}...
            </div>

            <div class="backup-diff-badges">
              <span class="badge badge--added" title="Líneas agregadas respecto al anterior">
                +{{ b.lines_added }}
              </span>
              <span class="badge badge--removed" title="Líneas eliminadas">
                -{{ b.lines_removed }}
              </span>
              <span
                v-if="b.has_binary_backup"
                class="badge badge--bin-available"
                title="Archivo binario .backup disponible"
              >
                📦 .backup
              </span>
            </div>

            <div class="backup-actions">
              <button
                type="button"
                class="btn-text"
                :class="{ 'btn-text--active': selectedBaseId === b.id }"
                title="Fijar como Base (panel izquierdo)"
                @click.stop="selectCardAsBase(b.id)"
              >
                {{ t('backups_diff.btn_base_left') }}
              </button>
              <button
                type="button"
                class="btn-text"
                :class="{ 'btn-text--active': selectedTargetId === b.id }"
                title="Fijar como Objetivo (panel derecho)"
                @click.stop="selectCardAsTarget(b.id)"
              >
                {{ t('backups_diff.btn_target_right') }}
              </button>
              <button
                type="button"
                class="btn-icon"
                :title="t('backups_diff.download_rsc_title')"
                :aria-label="t('backups_diff.download_rsc_title')"
                @click.stop="downloadBackup(b.id, 'rsc')"
              >
                📜
              </button>
              <button
                type="button"
                class="btn-icon"
                :class="{ 'btn-icon--disabled': !b.has_binary_backup }"
                :disabled="!b.has_binary_backup"
                :title="
                  b.has_binary_backup
                    ? t('backups_diff.download_backup_title')
                    : t('backups_diff.no_binary_title')
                "
                aria-label="Descargar binario .backup"
                @click.stop="downloadBackup(b.id, 'backup')"
              >
                💾
              </button>
            </div>
          </li>
        </ul>
      </section>

      <!-- Columna Derecha: Comparador Visual Diff -->
      <section class="diff-viewer-panel" aria-labelledby="diff-viewer-title">
        <h2 id="diff-viewer-title" class="sr-only">
          {{ t('backups_diff.panel_title', 'Comparador visual de diferencias') }}
        </h2>
        <!-- Barra de herramientas del comparador -->
        <div class="diff-toolbar">
          <div class="diff-selectors">
            <label class="diff-label">
              {{ t('backups_diff.label_base') }}
              <select
                v-model="selectedBaseId"
                class="diff-select"
                aria-label="Seleccionar versión base"
                @change="compareDiff"
              >
                <option v-for="b in backups" :key="b.id" :value="b.id">
                  {{ new Date(b.created_at).toLocaleDateString() }} (v{{ b.ros_version_at_backup }})
                </option>
              </select>
            </label>

            <span class="diff-vs">vs</span>

            <label class="diff-label">
              {{ t('backups_diff.label_target') }}
              <select
                v-model="selectedTargetId"
                class="diff-select"
                aria-label="Seleccionar versión objetivo"
                @change="compareDiff"
              >
                <option value="LIVE">{{ t('backups_diff.live_state_option') }}</option>
                <option v-for="b in backups" :key="b.id" :value="b.id">
                  {{ new Date(b.created_at).toLocaleDateString() }} (v{{ b.ros_version_at_backup }})
                </option>
              </select>
            </label>
          </div>

          <div class="diff-modes">
            <span class="diff-stats">
              <span class="badge badge--added">+{{ diffSummary.added }}</span>
              <span class="badge badge--removed">-{{ diffSummary.removed }}</span>
            </span>

            <div class="btn-group" role="group" aria-label="Modo de visualización diff">
              <button
                type="button"
                class="btn-toggle"
                :class="{ 'btn-toggle--active': viewMode === 'split' }"
                @click="viewMode = 'split'"
              >
                {{ t('backups_diff.mode_split') }}
              </button>
              <button
                type="button"
                class="btn-toggle"
                :class="{ 'btn-toggle--active': viewMode === 'unified' }"
                @click="viewMode = 'unified'"
              >
                {{ t('backups_diff.mode_unified') }}
              </button>
            </div>

            <div class="keyboard-hint" title="Usa las teclas 'n' y 'p' para navegar diferencias">
              <kbd>n</kbd> {{ t('backups_diff.keyboard_hint').split('/')[0] }} / <kbd>p</kbd>
              {{ t('backups_diff.keyboard_hint').split('/')[1] }}
            </div>
          </div>
        </div>

        <!-- Estado vacío si no hay respaldos -->
        <div v-if="backups.length === 0 && !loading" class="diff-empty-state">
          <p>{{ t('backups_diff.empty_state_title') }}</p>
          <p class="diff-empty-sub">
            {{ t('backups_diff.empty_state_desc') }}
          </p>
        </div>

        <!-- Área de código diff -->
        <div v-else-if="diffLoading" class="diff-loading">
          {{ t('backups_diff.calculating_diff') }}
        </div>

        <!-- Modo Lado a Lado (Split) -->
        <div
          v-else-if="viewMode === 'split'"
          class="diff-split-container"
          tabindex="0"
          aria-label="Comparación lado a lado de scripts RouterOS"
        >
          <div class="split-pane split-pane--left">
            <div class="pane-header">Base: {{ selectedBaseId }}</div>
            <table class="diff-table">
              <tbody>
                <tr
                  v-for="(row, idx) in splitRows"
                  :key="`left-${idx}`"
                  class="diff-row"
                  :class="{
                    'diff-row--removed': row.oldType === 'removed',
                    'diff-row--empty': !row.oldText && row.oldText !== '',
                    'diff-row--active': idx === activeSplitRowIdx,
                  }"
                >
                  <td class="line-num">{{ row.oldLine || '' }}</td>
                  <td class="line-code">
                    <code>{{ row.oldText || '' }}</code>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="split-pane split-pane--right">
            <div class="pane-header">
              Objetivo: {{ selectedTargetId === 'LIVE' ? '🔴 LIVE' : selectedTargetId }}
            </div>
            <table class="diff-table">
              <tbody>
                <tr
                  v-for="(row, idx) in splitRows"
                  :key="`right-${idx}`"
                  class="diff-row"
                  :class="{
                    'diff-row--added': row.newType === 'added',
                    'diff-row--empty': !row.newText && row.newText !== '',
                    'diff-row--active': idx === activeSplitRowIdx,
                  }"
                >
                  <td class="line-num">{{ row.newLine || '' }}</td>
                  <td class="line-code">
                    <code>{{ row.newText || '' }}</code>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Modo Unificado (Unified) -->
        <div
          v-else
          class="diff-unified-container"
          tabindex="0"
          aria-label="Comparación unificada de scripts RouterOS"
        >
          <table class="diff-table">
            <thead>
              <tr>
                <th class="th-num" scope="col">Old</th>
                <th class="th-num" scope="col">New</th>
                <th class="th-marker" scope="col">+/-</th>
                <th class="th-code" scope="col">Instrucción RouterOS</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(line, idx) in diffLines"
                :key="`uni-${idx}`"
                class="diff-row"
                :class="{
                  'diff-row--added': line.type === 'added',
                  'diff-row--removed': line.type === 'removed',
                  'diff-row--active': idx === activeUnifiedLineIdx,
                }"
              >
                <td class="line-num">{{ line.lineOld || '' }}</td>
                <td class="line-num">{{ line.lineNew || '' }}</td>
                <td class="line-marker">
                  {{ line.type === 'added' ? '+' : line.type === 'removed' ? '-' : ' ' }}
                </td>
                <td class="line-code">
                  <code>{{ line.text }}</code>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <!-- Modal de Respaldo Simultáneo Multi-Equipo -->
    <div
      v-if="isBatchModalOpen"
      id="modal-batch-backup"
      class="batch-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-batch-backup-title"
      @click.self="isBatchModalOpen = false"
    >
      <div class="batch-modal">
        <header class="batch-modal-header">
          <div>
            <h2 id="modal-batch-backup-title" class="batch-modal-title">
              📦 Respaldo Simultáneo de Múltiples Equipos (.rsc)
            </h2>
            <p class="batch-modal-subtitle">
              Selecciona los routers a respaldar. Los equipos sin cambios aplicarán deduplicación
              inteligente SHA-256.
            </p>
          </div>
          <button
            type="button"
            class="btn-close-batch"
            aria-label="Cerrar modal de respaldo múltiple"
            @click="isBatchModalOpen = false"
          >
            ✕
          </button>
        </header>

        <div class="batch-toolbar">
          <label for="batch-backup-search" class="sr-only"> Buscar equipo por nombre o IP </label>
          <input
            id="batch-backup-search"
            v-model="batchSearchQuery"
            type="search"
            class="form-select batch-search-input"
            aria-label="Buscar equipo por nombre o IP"
            placeholder="Buscar equipo por nombre o IP..."
          />
          <div class="batch-quick-actions">
            <button
              id="btn-batch-select-all"
              type="button"
              class="btn-text"
              @click="selectAllBatchRouters"
            >
              ☑ Todos ({{ filteredBatchRouters.length }})
            </button>
            <button
              id="btn-batch-select-online"
              type="button"
              class="btn-text"
              @click="selectOnlineBatchRouters"
            >
              🟢 Solo Online
            </button>
            <button
              id="btn-batch-clear-all"
              type="button"
              class="btn-text"
              aria-label="Limpiar selección"
              @click="clearBatchRouters"
            >
              ✕ Limpiar
            </button>
          </div>
        </div>

        <div class="batch-routers-list" role="group" aria-label="Lista de equipos para respaldo">
          <label
            v-for="r in filteredBatchRouters"
            :key="r.id"
            class="batch-router-item"
            :class="{
              'batch-router-item--selected': selectedBatchRouterIds.includes(r.id),
            }"
          >
            <input
              :id="`chk-batch-router-${r.id}`"
              v-model="selectedBatchRouterIds"
              type="checkbox"
              :value="r.id"
            />
            <div class="batch-router-info">
              <strong>{{ r.display_name }}</strong>
              <span class="batch-router-ip">{{ r.ip_address || r.api_base_url || '—' }}</span>
            </div>
            <span
              class="badge-pill"
              :class="isRouterOnline(r) ? 'badge-pill--base' : 'badge-pill--target'"
            >
              {{ isRouterOnline(r) ? '● ONLINE' : '▲ OFFLINE' }}
            </span>
          </label>
        </div>

        <div
          v-if="batchResults"
          class="batch-results-box"
          role="region"
          aria-label="Resultados del respaldo por lote"
        >
          <div class="batch-results-summary">
            <span class="badge badge--added">✅ {{ batchResults.created_count }} Nuevos</span>
            <span class="badge badge--bin-available">
              ℹ️ {{ batchResults.deduplicated_count }} Deduplicados
            </span>
            <span v-if="batchResults.failed_count > 0" class="badge badge--removed">
              ⚠️ {{ batchResults.failed_count }} Fallidos
            </span>
          </div>
          <ul class="batch-results-list">
            <li
              v-for="resItem in batchResults.results"
              :key="resItem.router_id"
              class="batch-result-row"
            >
              <strong>{{ resItem.display_name }}</strong>
              <span>
                {{
                  resItem.status === 'CREATED'
                    ? '✅ Creado'
                    : resItem.status === 'IDENTICAL_SKIPPED_DEDUPLICATED'
                      ? 'ℹ️ Sin cambios (Deduplicado)'
                      : `⚠️ ${resItem.message}`
                }}
              </span>
            </li>
          </ul>
        </div>

        <footer class="batch-modal-footer">
          <button type="button" class="btn-text" @click="isBatchModalOpen = false">Cerrar</button>
          <button
            id="btn-execute-batch-backup"
            type="button"
            class="btn btn--primary"
            :disabled="isBatchRunning || selectedBatchRouterIds.length === 0"
            @click="executeBatchBackup"
          >
            {{
              isBatchRunning
                ? '⏳ Respaldando equipos...'
                : `🚀 Respaldar Equipos Seleccionados (${selectedBatchRouterIds.length})`
            }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style scoped>
  .diff-view {
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    padding: 1.25rem;
    color: #e2e8f0;
  }

  .diff-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .diff-title {
    font-size: 1.35rem;
    font-weight: 700;
    color: #38bdf8;
    margin: 0;
  }

  .diff-subtitle {
    font-size: 0.85rem;
    color: #94a3b8;
    margin: 0.25rem 0 0;
  }

  .diff-header-actions {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    flex-wrap: wrap;
  }

  .filter-label {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .form-select {
    background-color: var(--rg-bg-surface, #0f172a);
    color: var(--rg-text-primary, #e2e8f0);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: 6px;
    padding: 0.45rem 0.75rem;
    font-size: 0.82rem;
    font-family: var(--rg-font-mono, monospace);
    cursor: pointer;
    outline: none;
    transition:
      border-color 0.15s ease,
      box-shadow 0.15s ease;
  }

  .form-select:hover,
  .form-select:focus {
    border-color: var(--rg-accent-cyan, #38bdf8);
    box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.15);
  }

  .form-select option {
    background-color: var(--rg-bg-surface, #0f172a);
    color: var(--rg-text-primary, #e2e8f0);
  }

  .btn {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.5rem 1rem;
    font-size: 0.85rem;
    font-weight: 600;
    border-radius: 4px;
    cursor: pointer;
    border: 1px solid transparent;
  }

  .btn--primary {
    background-color: #0369a1;
    color: #ffffff;
    border-color: #075985;
  }

  .btn--primary:hover:not(:disabled) {
    background-color: #075985;
  }

  .alert {
    padding: 0.75rem 1rem;
    border-radius: 4px;
    font-size: 0.85rem;
  }

  .alert--success {
    background-color: rgba(34, 197, 94, 0.15);
    border: 1px solid rgba(34, 197, 94, 0.4);
    color: #4ade80;
  }

  .alert--error {
    background-color: rgba(239, 68, 68, 0.15);
    border: 1px solid rgba(239, 68, 68, 0.4);
    color: #f87171;
  }

  .diff-layout {
    display: grid;
    grid-template-columns: 320px 1fr;
    gap: 1.25rem;
    align-items: start;
  }

  @media (max-width: 1024px) {
    .diff-layout {
      grid-template-columns: 1fr;
    }
  }

  /* Sidebar Backups */
  .backups-sidebar {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 1rem;
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .sidebar-heading {
    font-size: 0.95rem;
    font-weight: 600;
    color: #cbd5e1;
    margin: 0;
  }

  .backups-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .backup-card {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 0.75rem;
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .backup-card:hover {
    border-color: #475569;
    background: #253349;
    transform: translateY(-1px);
  }

  .backup-card--selected {
    border-color: #38bdf8 !important;
    background: #1e2e4a !important;
    box-shadow: 0 0 0 1px rgba(56, 189, 248, 0.4);
  }

  .backup-card--target {
    border-color: #34d399 !important;
    box-shadow: 0 0 0 1px rgba(52, 211, 153, 0.4);
  }

  .backup-top-badges {
    display: flex;
    align-items: center;
    gap: 0.35rem;
  }

  .badge-pill {
    font-size: 0.65rem;
    font-weight: 800;
    padding: 0.1rem 0.35rem;
    border-radius: 9999px;
    letter-spacing: 0.05em;
  }

  .badge-pill--base {
    background: rgba(56, 189, 248, 0.2);
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.6);
  }

  .badge-pill--target {
    background: rgba(52, 211, 153, 0.2);
    color: #34d399;
    border: 1px solid rgba(52, 211, 153, 0.6);
  }

  .badge--bin-available {
    background: rgba(168, 85, 247, 0.2);
    color: #c084fc;
    border: 1px solid rgba(168, 85, 247, 0.4);
  }

  .btn-icon--disabled {
    opacity: 0.35;
    cursor: not-allowed !important;
    pointer-events: none;
  }

  .backup-card-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }

  .backup-date {
    font-size: 0.8rem;
    font-weight: 600;
    color: #f1f5f9;
  }

  .ros-tag {
    font-size: 0.7rem;
    background: #0369a1;
    color: white;
    padding: 0.1rem 0.4rem;
    border-radius: 3px;
  }

  .backup-hash {
    font-family: monospace;
    font-size: 0.75rem;
    color: #94a3b8;
  }

  .backup-diff-badges {
    display: flex;
    gap: 0.5rem;
  }

  .badge {
    font-size: 0.75rem;
    font-family: monospace;
    font-weight: 700;
    padding: 0.1rem 0.4rem;
    border-radius: 3px;
  }

  .badge--added {
    background: rgba(34, 197, 94, 0.2);
    color: #4ade80;
    border: 1px solid rgba(34, 197, 94, 0.4);
  }

  .badge--removed {
    background: rgba(239, 68, 68, 0.2);
    color: #fca5a5;
    border: 1px solid rgba(239, 68, 68, 0.4);
  }

  .backup-actions {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.35rem;
    align-items: center;
  }

  .btn-text {
    background: transparent;
    border: 1px solid #475569;
    color: #cbd5e1;
    font-size: 0.75rem;
    padding: 0.2rem 0.5rem;
    border-radius: 3px;
    cursor: pointer;
  }

  .btn-text--active {
    background: #0369a1;
    color: white;
    border-color: #38bdf8;
  }

  .btn-icon {
    background: transparent;
    border: 1px solid #475569;
    font-size: 0.8rem;
    padding: 0.2rem 0.4rem;
    border-radius: 3px;
    cursor: pointer;
  }

  /* Comparador Panel */
  .diff-viewer-panel {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }

  .diff-toolbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: #1e293b;
    padding: 0.75rem 1rem;
    border-bottom: 1px solid #334155;
    flex-wrap: wrap;
    gap: 0.75rem;
  }

  .diff-selectors {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }

  .diff-label {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    font-size: 0.8rem;
    color: #cbd5e1;
  }

  .diff-select {
    background: #0f172a;
    color: #e2e8f0;
    border: 1px solid #475569;
    border-radius: 4px;
    padding: 0.3rem 0.5rem;
    font-size: 0.8rem;
  }

  .diff-vs {
    font-weight: 700;
    color: #94a3b8;
    font-size: 0.8rem;
  }

  .diff-modes {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }

  .diff-stats {
    display: flex;
    gap: 0.35rem;
  }

  .btn-group {
    display: flex;
    border: 1px solid #475569;
    border-radius: 4px;
    overflow: hidden;
  }

  .btn-toggle {
    background: #0f172a;
    color: #94a3b8;
    border: none;
    padding: 0.3rem 0.6rem;
    font-size: 0.75rem;
    cursor: pointer;
  }

  .btn-toggle--active {
    background: #0369a1;
    color: #ffffff;
  }

  .keyboard-hint {
    font-size: 0.75rem;
    color: #94a3b8;
  }

  kbd {
    background: #334155;
    color: #f1f5f9;
    padding: 0.1rem 0.3rem;
    border-radius: 3px;
    font-size: 0.7rem;
    font-family: monospace;
  }

  /* Tablas de diff */
  .diff-split-container {
    display: grid;
    grid-template-columns: 1fr 1fr;
    overflow-x: auto;
  }

  .split-pane {
    display: flex;
    flex-direction: column;
  }

  .split-pane--left {
    border-right: 1px solid #334155;
  }

  .pane-header {
    background: #182234;
    padding: 0.35rem 0.75rem;
    font-size: 0.75rem;
    font-weight: 600;
    color: #94a3b8;
    border-bottom: 1px solid #1e293b;
  }

  .diff-unified-container {
    overflow-x: auto;
  }

  .diff-table {
    width: 100%;
    border-collapse: collapse;
    font-family: monospace;
    font-size: 0.8rem;
  }

  .diff-table th {
    background: #182234;
    padding: 0.35rem 0.5rem;
    text-align: left;
    font-size: 0.75rem;
    color: #94a3b8;
    border-bottom: 1px solid #1e293b;
  }

  .th-num {
    width: 45px;
  }

  .th-marker {
    width: 30px;
    text-align: center;
  }

  .diff-row {
    line-height: 1.4;
  }

  .diff-row--added {
    background-color: rgba(34, 197, 94, 0.18);
  }

  .diff-row--removed {
    background-color: rgba(239, 68, 68, 0.18);
  }

  .diff-row--empty {
    background-color: rgba(15, 23, 42, 0.4);
  }

  .diff-row--active {
    outline: 1px solid #38bdf8;
    background-color: rgba(56, 189, 248, 0.16);
  }

  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }

  .line-num {
    width: 45px;
    padding: 0.15rem 0.5rem;
    text-align: right;
    color: #94a3b8;
    font-variant-numeric: tabular-nums;
    user-select: none;
    border-right: 1px solid #1e293b;
  }

  .line-marker {
    width: 30px;
    text-align: center;
    font-weight: 700;
    user-select: none;
  }

  .diff-row--added .line-marker {
    color: #4ade80;
  }

  .diff-row--removed .line-marker {
    color: #f87171;
  }

  .line-code {
    padding: 0.15rem 0.75rem;
    white-space: pre-wrap;
    word-break: break-all;
  }

  .line-code code {
    font-family: 'JetBrains Mono', 'Fira Code', monospace;
  }

  .diff-loading,
  .sidebar-loading,
  .sidebar-empty {
    padding: 2rem;
    text-align: center;
    color: #94a3b8;
    font-size: 0.85rem;
  }

  /* Modal de Respaldo por Lote */
  .batch-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(15, 23, 42, 0.75);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1000;
    padding: 1rem;
  }

  .batch-modal {
    background: var(--rg-surface, #1e293b);
    border: 1px solid var(--rg-border, #334155);
    border-radius: 12px;
    width: 100%;
    max-width: 640px;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.5);
  }

  .batch-modal-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 1.25rem 1.5rem;
    border-bottom: 1px solid var(--rg-border, #334155);
    gap: 1rem;
  }

  .batch-modal-title {
    font-size: 1.15rem;
    font-weight: 700;
    color: #38bdf8;
    margin: 0;
  }

  .batch-modal-subtitle {
    font-size: 0.8rem;
    color: #94a3b8;
    margin: 0.25rem 0 0;
  }

  .btn-close-batch {
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 1.25rem;
    cursor: pointer;
    padding: 0.25rem 0.5rem;
    border-radius: 4px;
    line-height: 1;
    transition: color 0.15s;
  }

  .btn-close-batch:hover {
    color: #f87171;
  }

  .batch-toolbar {
    padding: 1rem 1.5rem;
    border-bottom: 1px solid var(--rg-border, #334155);
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
    background: rgba(15, 23, 42, 0.3);
  }

  .batch-search-input {
    width: 100%;
    padding: 0.5rem 0.75rem;
    background: var(--rg-bg, #0f172a);
    border: 1px solid var(--rg-border, #334155);
    border-radius: 6px;
    color: #f8fafc;
    font-size: 0.85rem;
  }

  .batch-quick-actions {
    display: flex;
    gap: 0.75rem;
    align-items: center;
    flex-wrap: wrap;
  }

  .batch-routers-list {
    flex: 1;
    overflow-y: auto;
    padding: 0.75rem 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
    max-height: 320px;
  }

  .batch-router-item {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0.6rem 0.85rem;
    border: 1px solid var(--rg-border, #334155);
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.15s ease;
    background: rgba(30, 41, 59, 0.4);
  }

  .batch-router-item:hover {
    border-color: #38bdf8;
    background: rgba(56, 189, 248, 0.05);
  }

  .batch-router-item--selected {
    border-color: #0284c7;
    background: rgba(14, 165, 233, 0.12);
  }

  .batch-router-info {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-width: 0;
  }

  .batch-router-info strong {
    font-size: 0.88rem;
    color: #f1f5f9;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .batch-router-ip {
    font-size: 0.75rem;
    color: #94a3b8;
    font-family: monospace;
  }

  .batch-results-box {
    margin: 0.75rem 1.5rem;
    padding: 0.85rem;
    background: rgba(15, 23, 42, 0.6);
    border: 1px solid var(--rg-border, #334155);
    border-radius: 8px;
    max-height: 180px;
    overflow-y: auto;
  }

  .batch-results-summary {
    display: flex;
    gap: 0.5rem;
    margin-bottom: 0.5rem;
    flex-wrap: wrap;
  }

  .batch-results-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    font-size: 0.8rem;
  }

  .batch-result-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 0.2rem 0;
    border-bottom: 1px dashed rgba(51, 65, 85, 0.5);
  }

  .batch-modal-footer {
    display: flex;
    justify-content: flex-end;
    align-items: center;
    gap: 0.75rem;
    padding: 1rem 1.5rem;
    border-top: 1px solid var(--rg-border, #334155);
    background: rgba(15, 23, 42, 0.4);
  }
</style>
