<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { useI18n } from '@/composables/useI18n';
  import FieldTechMobileView from '@/components/field/FieldTechMobileView.vue';

  const { t } = useI18n();
</script>

<template>
  <div class="field-tech-operations-view" role="region" :aria-label="t('field_tech.view_aria')">
    <FieldTechMobileView />
  </div>
</template>

<style scoped>
  .field-tech-operations-view {
    min-height: calc(100vh - 60px);
    background: var(--rg-bg-canvas);
    color: var(--rg-text-primary);
    display: flex;
    justify-content: center;
    align-items: flex-start;
    padding: 1rem 0;
  }
</style>
