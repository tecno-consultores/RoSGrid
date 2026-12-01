<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { http } from '@/api/httpClient';
  import { useIpamStore } from '@/stores/useIpamStore';
  import { useI18n } from '@/composables/useI18n';

  const { t } = useI18n();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'assigned', message: string): void;
  }>();

  const ipamStore = useIpamStore();
  const errorMessage = ref('');
  const statusMessage = ref('');

  const corpForm = ref({
    clientName: '',
    contractCode: '',
    prefixLength: 48,
    baseSupernetId: '',
    bgpAsn: '',
    reverseDnsNs: 'ns1.cliente-corp.com',
    description: '',
  });

  const apiCalculatedPrefix = ref<string>('');

  function expandIpv6ToBigInt(addr: string): bigint {
    const clean = addr.trim();
    const parts = clean.split('::');
    if (parts.length > 2) return 0n;
    const left = parts[0] ? parts[0].split(':').filter(Boolean) : [];
    const right = parts.length === 2 && parts[1] ? parts[1].split(':').filter(Boolean) : [];
    const missing = parts.length === 2 ? Math.max(0, 8 - left.length - right.length) : 0;
    const groups = [...left, ...Array<string>(missing).fill('0'), ...right].slice(0, 8);
    while (groups.length < 8) {
      groups.push('0');
    }
    return groups.reduce((acc, g) => (acc << 16n) | BigInt(parseInt(g, 16) || 0), 0n);
  }

  function findLongestZeroRun(hextets: string[]): { start: number; len: number } {
    let bestStart = -1;
    let bestLen = 0;
    let curStart = -1;
    let curLen = 0;
    for (const [idx, val] of hextets.entries()) {
      if (val === '0') {
        if (curStart === -1) curStart = idx;
        curLen += 1;
        if (curLen > bestLen) {
          bestStart = curStart;
          bestLen = curLen;
        }
      } else {
        curStart = -1;
        curLen = 0;
      }
    }
    return { start: bestStart, len: bestLen };
  }

  function formatIpv6FromBigInt(value: bigint): string {
    const hextets: string[] = [];
    for (let i = 7; i >= 0; i--) {
      const part = Number((value >> BigInt(i * 16)) & 0xffffn);
      hextets.push(part.toString(16));
    }
    const { start, len } = findLongestZeroRun(hextets);
    if (len < 2) {
      return hextets.join(':');
    }
    const head = hextets.slice(0, start).join(':');
    const tail = hextets.slice(start + len).join(':');
    return `${head}::${tail}`;
  }

  function parseIpv6Cidr(cidr: string): { net: bigint; len: number } | null {
    const [ipPart, lenPart] = cidr.split('/');
    const len = Number(lenPart);
    if (!ipPart || !Number.isInteger(len) || len < 0 || len > 128) return null;
    const raw = expandIpv6ToBigInt(ipPart);
    const shift = BigInt(128 - len);
    const net = shift === 128n ? 0n : (raw >> shift) << shift;
    return { net, len };
  }

  function computeRfc4291FallbackPrefix(supernetCidr: string, targetLen: number): string {
    const parsed = parseIpv6Cidr(supernetCidr);
    if (!parsed) return '';
    const effectiveLen = Math.max(parsed.len, Math.min(128, targetLen));
    const step = 1n << BigInt(128 - effectiveLen);
    const superEnd = parsed.net + (1n << BigInt(128 - parsed.len));

    const existingRanges = ipamStore.prefixes
      .filter((p) => p.ip_family === 'IPv6' && p.prefix !== supernetCidr)
      .map((p) => parseIpv6Cidr(p.prefix))
      .filter((r): r is { net: bigint; len: number } => r !== null)
      .map((r) => ({ start: r.net, end: r.net + (1n << BigInt(128 - r.len)) }));

    let candidate = parsed.net;
    let attempts = 0;
    while (candidate + step <= superEnd && attempts < 4096) {
      const candEnd = candidate + step;
      const overlaps = existingRanges.some((r) => candidate < r.end && candEnd > r.start);
      if (!overlaps) {
        return `${formatIpv6FromBigInt(candidate)}/${effectiveLen}`;
      }
      candidate += step;
      attempts += 1;
    }
    return `${formatIpv6FromBigInt(parsed.net)}/${effectiveLen}`;
  }

  // Prefijos IPv6 disponibles para carving
  const availableV6Supernets = computed(() => {
    return ipamStore.prefixes.filter(
      (p) => p.ip_family === 'IPv6' && p.role === 'CUSTOMER_CORPORATE',
    );
  });

  const fallbackCalculatedPrefix = computed(() => {
    if (!corpForm.value.baseSupernetId) return '';
    const supernet = ipamStore.prefixes.find((p) => p.id === corpForm.value.baseSupernetId);
    if (!supernet) return '';
    return computeRfc4291FallbackPrefix(supernet.prefix, corpForm.value.prefixLength);
  });

  const calculatedPrefixPreview = computed(() => {
    if (!corpForm.value.baseSupernetId) return '';
    return apiCalculatedPrefix.value || fallbackCalculatedPrefix.value;
  });

  watch(
    () => [corpForm.value.baseSupernetId, corpForm.value.prefixLength] as const,
    async ([supernetId, targetLen]) => {
      apiCalculatedPrefix.value = '';
      if (!supernetId) return;
      const supernet = ipamStore.prefixes.find((p) => p.id === supernetId);
      if (!supernet) return;
      try {
        const res = await http.get<{ next_available?: string; is_subnet?: boolean }>(
          `/api/v1/ipam/prefixes/${encodeURIComponent(supernetId)}/next-available?prefix_length=${targetLen}`,
        );
        if (
          corpForm.value.baseSupernetId !== supernetId ||
          corpForm.value.prefixLength !== targetLen
        ) {
          return;
        }
        const rawNext = res.data?.next_available;
        if (res.data?.is_subnet && typeof rawNext === 'string' && rawNext.includes('/')) {
          const parsedNext = parseIpv6Cidr(rawNext);
          if (parsedNext) {
            const aligned = parseIpv6Cidr(`${rawNext.split('/')[0]}/${targetLen}`);
            if (aligned) {
              apiCalculatedPrefix.value = `${formatIpv6FromBigInt(aligned.net)}/${targetLen}`;
            }
          }
        }
      } catch {
        // Mantiene el fallback aritmético RFC 4291 válido cuando el backend no está disponible
      }
    },
  );

  const generatedMikrotikCommand = computed(() => {
    return `/ipv6/route add dst-address=${calculatedPrefixPreview.value} blackhole comment="CORP-${corpForm.value.clientName || 'CLIENT'}"`;
  });

  async function handleAssignCorporatePrefix() {
    if (!corpForm.value.clientName.trim() || !calculatedPrefixPreview.value) return;
    errorMessage.value = '';
    statusMessage.value = '';

    try {
      const targetSupernetId = corpForm.value.baseSupernetId;
      const selectedSupernet = ipamStore.prefixes.find((p) => p.id === targetSupernetId);
      const fallbackVrfId = ipamStore.vrfs.length > 0 ? ipamStore.vrfs[0].id : '';
      const vrfId = selectedSupernet?.vrf_id || fallbackVrfId;
      await ipamStore.createPrefix({
        vrf_id: vrfId,
        parent_id: targetSupernetId || undefined,
        prefix: calculatedPrefixPreview.value,
        ip_family: 'IPv6',
        role: 'CUSTOMER_CORPORATE',
        default_child_prefix_len: 64,
        description: t('ipam.corp_ipv6_modal.desc_template', {
          client: corpForm.value.clientName,
          contract: corpForm.value.contractCode || 'N/A',
          dns: corpForm.value.reverseDnsNs,
        }),
      });
      const assignedMsg = t('ipam.corp_ipv6_modal.msg_assigned', {
        prefix: calculatedPrefixPreview.value,
      });
      statusMessage.value = assignedMsg;
      emit('assigned', assignedMsg);
      emit('close');
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value =
        err?.detail ||
        err?.response?.data?.detail ||
        err?.message ||
        t('ipam.corp_ipv6_modal.err_assign');
    }
  }

  function handleEscapeKey(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      emit('close');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleEscapeKey);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleEscapeKey);
    }
  });
</script>

<template>
  <div class="rg-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="corp-modal-title">
    <div class="rg-modal rg-modal--corp">
      <header class="modal-header">
        <h3 id="corp-modal-title">{{ t('ipam.corp_ipv6_modal.title') }}</h3>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('common.close')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <form class="modal-body" @submit.prevent="handleAssignCorporatePrefix">
        <div
          v-if="errorMessage"
          class="alert-banner alert-banner--error"
          role="alert"
          aria-live="assertive"
        >
          ⚠️ {{ errorMessage }}
        </div>
        <div
          v-if="statusMessage"
          class="alert-banner alert-banner--success"
          role="status"
          aria-live="polite"
        >
          ✓ {{ statusMessage }}
        </div>
        <div class="info-banner">
          {{ t('ipam.corp_ipv6_modal.info_banner_pre') }}<strong>/48</strong>, <strong>/52</strong>
          {{ t('common.or') }} <strong>/56</strong>{{ t('ipam.corp_ipv6_modal.info_banner_post') }}
        </div>

        <div class="form-row">
          <div class="form-group flex-1">
            <label for="corp-client">{{ t('ipam.corp_ipv6_modal.lbl_client') }}</label>
            <input
              id="corp-client"
              v-model="corpForm.clientName"
              type="text"
              class="rg-input"
              :placeholder="t('ipam.corp_ipv6_modal.ph_client')"
              required
            />
          </div>
          <div class="form-group w-30">
            <label for="corp-contract">{{ t('ipam.corp_ipv6_modal.lbl_contract') }}</label>
            <input
              id="corp-contract"
              v-model="corpForm.contractCode"
              type="text"
              class="rg-input"
              placeholder="J-12345678-0"
            />
          </div>
        </div>

        <div class="form-row">
          <div class="form-group flex-1">
            <label for="corp-supernet">{{ t('ipam.corp_ipv6_modal.lbl_supernet') }}</label>
            <select id="corp-supernet" v-model="corpForm.baseSupernetId" class="rg-input">
              <option value="">{{ t('ipam.corp_ipv6_modal.opt_select_supernet') }}</option>
              <option v-for="sup in availableV6Supernets" :key="sup.id" :value="sup.id">
                {{ sup.prefix }} ({{
                  sup.description || t('ipam.corp_ipv6_modal.corporate_fallback')
                }})
              </option>
            </select>
          </div>
          <div class="form-group w-30">
            <label for="corp-len">{{ t('ipam.corp_ipv6_modal.lbl_block_size') }}</label>
            <select id="corp-len" v-model.number="corpForm.prefixLength" class="rg-input">
              <option :value="48">{{ t('ipam.corp_ipv6_modal.opt_48') }}</option>
              <option :value="52">{{ t('ipam.corp_ipv6_modal.opt_52') }}</option>
              <option :value="56">{{ t('ipam.corp_ipv6_modal.opt_56') }}</option>
            </select>
          </div>
        </div>

        <div class="form-row">
          <div class="form-group flex-1">
            <label for="corp-dns">{{ t('ipam.corp_ipv6_modal.lbl_reverse_dns') }}</label>
            <input
              id="corp-dns"
              v-model="corpForm.reverseDnsNs"
              type="text"
              class="rg-input"
              :placeholder="t('ipam.corp_ipv6_modal.ph_reverse_dns')"
            />
          </div>
          <div class="form-group w-30">
            <label for="corp-asn">{{ t('ipam.corp_ipv6_modal.lbl_asn') }}</label>
            <input
              id="corp-asn"
              v-model="corpForm.bgpAsn"
              type="text"
              class="rg-input"
              :placeholder="t('ipam.corp_ipv6_modal.ph_asn')"
            />
          </div>
        </div>

        <!-- Preview del Prefijo -->
        <div class="preview-box">
          <div class="preview-label">{{ t('ipam.corp_ipv6_modal.preview_label') }}</div>
          <div class="preview-cidr">{{ calculatedPrefixPreview }}</div>
          <div class="preview-command-label">{{ t('ipam.corp_ipv6_modal.preview_cmd_label') }}</div>
          <code class="preview-command">{{ generatedMikrotikCommand }}</code>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-rg btn-rg--secondary" @click="emit('close')">
            {{ t('common.cancel') }}
          </button>
          <button
            type="submit"
            class="btn-rg btn-rg--purple"
            :disabled="!corpForm.clientName.trim() || !calculatedPrefixPreview"
          >
            {{ t('ipam.corp_ipv6_modal.btn_submit') }}
          </button>
        </footer>
      </form>
    </div>
  </div>
</template>

<style scoped>
  .rg-modal--corp {
    max-width: 620px;
  }

  .info-banner {
    background: rgba(138, 43, 226, 0.15);
    border-left: 3px solid #8a2be2;
    color: #e9d5ff;
    padding: 0.65rem 0.85rem;
    border-radius: 4px;
    font-size: 0.8rem;
    margin-bottom: 1rem;
  }

  .alert-banner {
    padding: 0.65rem 0.85rem;
    border-radius: 6px;
    font-size: 0.82rem;
    margin-bottom: 0.85rem;
  }

  .alert-banner--error {
    background: var(--rg-status-critical-bg);
    border: 1px solid var(--rg-status-critical);
    color: var(--rg-status-critical-text);
  }

  .alert-banner--success {
    background: var(--rg-status-online-bg);
    border: 1px solid var(--rg-status-online);
    color: var(--rg-status-online-text);
  }

  .preview-box {
    margin: 1.25rem 0;
    padding: 0.85rem;
    background: #060a12;
    border: 1px solid rgba(138, 43, 226, 0.4);
    border-radius: 6px;
  }

  .preview-label {
    font-size: 0.75rem;
    color: #94a3b8;
    margin-bottom: 0.25rem;
  }

  .preview-cidr {
    font-family: monospace;
    font-size: 1.35rem;
    font-weight: 800;
    color: #c084fc;
    margin-bottom: 0.5rem;
  }

  .preview-command-label {
    font-size: 0.7rem;
    color: #64748b;
    margin-bottom: 0.2rem;
  }

  .preview-command {
    display: block;
    font-family: monospace;
    font-size: 0.75rem;
    background: #020617;
    color: #38bdf8;
    padding: 0.4rem 0.6rem;
    border-radius: 4px;
    overflow-x: auto;
  }
</style>
