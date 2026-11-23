<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
  import { useIpamStore } from '@/stores/useIpamStore';
  import { useI18n } from '@/composables/useI18n';

  const { t } = useI18n();

  const emit = defineEmits<{
    (e: 'close'): void;
  }>();

  const ipamStore = useIpamStore();

  const corpForm = ref({
    clientName: '',
    contractCode: '',
    prefixLength: 48,
    baseSupernetId: '',
    bgpAsn: '',
    reverseDnsNs: 'ns1.cliente-corp.com',
    description: '',
  });

  // Prefijos IPv6 disponibles para carving
  const availableV6Supernets = computed(() => {
    return ipamStore.prefixes.filter(
      (p) => p.ip_family === 'IPv6' && p.role === 'CUSTOMER_CORPORATE',
    );
  });

  const calculatedPrefixPreview = computed(() => {
    if (!corpForm.value.baseSupernetId) return '';
    const supernet = ipamStore.prefixes.find((p) => p.id === corpForm.value.baseSupernetId);
    if (!supernet) return '';
    const root = supernet.prefix.split('::')[0];
    return `${root}:b${corpForm.value.prefixLength}00::/${corpForm.value.prefixLength}`;
  });

  const generatedMikrotikCommand = computed(() => {
    return `/ipv6/route add dst-address=${calculatedPrefixPreview.value} blackhole comment="CORP-${corpForm.value.clientName || 'CLIENT'}"`;
  });

  async function handleAssignCorporatePrefix() {
    if (!corpForm.value.clientName.trim() || !calculatedPrefixPreview.value) return;

    try {
      const vrfId = ipamStore.vrfs.length > 0 ? ipamStore.vrfs[0].id : '';
      await ipamStore.createPrefix({
        vrf_id: vrfId,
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
      alert(t('ipam.corp_ipv6_modal.msg_assigned', { prefix: calculatedPrefixPreview.value }));
      emit('close');
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      alert(
        err?.detail ||
          err?.response?.data?.detail ||
          err?.message ||
          t('ipam.corp_ipv6_modal.err_assign'),
      );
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
