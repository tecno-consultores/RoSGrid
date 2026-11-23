<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import type { WebFigDynamic } from '@/types';
  import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue';
  import { useI18n } from '@/composables/useI18n';
  import type { SimpleQueueItem } from '@/types';

  const { t } = useI18n();

  const props = defineProps<{
    isOpen: boolean;
    isEditing: boolean;
    initialQueue?: SimpleQueueItem | null;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'save', payload: WebFigDynamic): void;
  }>();

  const name = ref('');
  const target = ref('');
  const maxLimit = ref('25M/50M');
  const limitAt = ref('');
  const burstLimit = ref('');
  const comment = ref('');
  const disabled = ref(false);
  const showAdvanced = ref(false);

  const presets = computed(() => [
    { label: '10M / 10M', value: '10M/10M' },
    { label: '25M / 50M', value: '25M/50M' },
    { label: '50M / 100M', value: '50M/100M' },
    { label: '100M / 300M', value: '100M/300M' },
    { label: '200M / 600M', value: '200M/600M' },
    { label: t('webfig.modals.simple_queue.preset_1g'), value: '1000M/1000M' },
  ]);

  watch(
    () => props.isOpen,
    (open) => {
      if (open) {
        if (props.isEditing && props.initialQueue) {
          const q = props.initialQueue as unknown as WebFigDynamic;
          name.value = String(q.name || '');
          target.value = String(q.target || '');
          maxLimit.value = String(q.max_limit || '25M/50M');
          limitAt.value = String(q.limit_at || '');
          burstLimit.value = String(q.burst_limit || '');
          comment.value = String(q.comment || '');
          disabled.value = Boolean(q.disabled);
          showAdvanced.value = Boolean(q.limit_at || q.burst_limit);
        } else {
          name.value = '';
          target.value = '';
          maxLimit.value = '25M/50M';
          limitAt.value = '';
          burstLimit.value = '';
          comment.value = '';
          disabled.value = false;
          showAdvanced.value = false;
        }
      }
    },
    { immediate: true },
  );

  function applyPreset(val: string) {
    maxLimit.value = val;
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Escape' && props.isOpen) {
      emit('close');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleKeydown);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleKeydown);
    }
  });

  function handleSubmit() {
    const payload: WebFigDynamic = {
      name: name.value.trim(),
      target: target.value.trim(),
      max_limit: maxLimit.value.trim(),
      disabled: disabled.value,
    };
    if (limitAt.value.trim()) payload.limit_at = limitAt.value.trim();
    if (burstLimit.value.trim()) payload.burst_limit = burstLimit.value.trim();
    if (comment.value.trim()) payload.comment = comment.value.trim();

    emit('save', payload);
  }
</script>

<template>
  <div
    v-if="isOpen"
    class="modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="queue-modal-title"
    @click.self="emit('close')"
    @keydown="handleKeydown"
  >
    <div class="modal-card" @click.stop>
      <header class="modal-header">
        <div>
          <h3 id="queue-modal-title" class="modal-title">
            {{
              isEditing
                ? t('webfig.modals.simple_queue.title_edit')
                : t('webfig.modals.simple_queue.title_new')
            }}
          </h3>
          <p class="modal-subtitle">
            {{ t('webfig.modals.simple_queue.subtitle') }}
          </p>
        </div>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('webfig.modals.simple_queue.close_aria')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <form class="modal-form" @submit.prevent="handleSubmit">
        <div class="form-grid">
          <!-- Nombre de la Cola -->
          <div class="form-group">
            <label for="queue-name" class="form-label">{{
              t('webfig.modals.simple_queue.lbl_name')
            }}</label>
            <input
              id="queue-name"
              v-model="name"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.simple_queue.ph_name')"
              required
            />
          </div>

          <!-- IP o Subred Target -->
          <div class="form-group">
            <label for="queue-target" class="form-label">{{
              t('webfig.modals.simple_queue.lbl_target')
            }}</label>
            <input
              id="queue-target"
              v-model="target"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.simple_queue.ph_target')"
              required
            />
          </div>

          <!-- Límite Máximo (Upload/Download) -->
          <div class="form-group form-group--full">
            <label for="queue-max-limit" class="form-label">
              {{ t('webfig.modals.simple_queue.lbl_max_limit') }}
            </label>
            <input
              id="queue-max-limit"
              v-model="maxLimit"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.simple_queue.ph_max_limit')"
              required
            />

            <!-- Presets Tácticos en 1 Clic -->
            <div class="presets-toolbar">
              <span class="presets-label">{{ t('webfig.modals.simple_queue.presets_label') }}</span>
              <div class="presets-buttons">
                <button
                  v-for="p in presets"
                  :key="p.value"
                  type="button"
                  class="btn-preset"
                  :class="{ 'btn-preset--active': maxLimit === p.value }"
                  @click="applyPreset(p.value)"
                >
                  {{ p.label }}
                </button>
              </div>
            </div>
          </div>

          <!-- Toggle Opciones Avanzadas -->
          <div class="form-group form-group--full">
            <button type="button" class="btn-toggle-advanced" @click="showAdvanced = !showAdvanced">
              {{
                showAdvanced
                  ? t('webfig.modals.simple_queue.hide_advanced')
                  : t('webfig.modals.simple_queue.show_advanced')
              }}
            </button>
          </div>

          <!-- Campos Avanzados -->
          <template v-if="showAdvanced">
            <div class="form-group">
              <label for="queue-limit-at" class="form-label">{{
                t('webfig.modals.simple_queue.lbl_limit_at')
              }}</label>
              <input
                id="queue-limit-at"
                v-model="limitAt"
                type="text"
                class="form-input font-tabular"
                :placeholder="t('webfig.modals.simple_queue.ph_limit_at')"
              />
            </div>

            <div class="form-group">
              <label for="queue-burst" class="form-label">{{
                t('webfig.modals.simple_queue.lbl_burst')
              }}</label>
              <input
                id="queue-burst"
                v-model="burstLimit"
                type="text"
                class="form-input font-tabular"
                :placeholder="t('webfig.modals.simple_queue.ph_burst')"
              />
            </div>
          </template>

          <!-- Comentario -->
          <div class="form-group form-group--full">
            <label for="queue-comment" class="form-label">{{
              t('webfig.modals.simple_queue.lbl_comment')
            }}</label>
            <input
              id="queue-comment"
              v-model="comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.modals.simple_queue.ph_comment')"
            />
          </div>

          <!-- Switch Deshabilitada -->
          <div class="form-group form-group--full">
            <label class="checkbox-label">
              <input v-model="disabled" type="checkbox" class="form-checkbox" />
              <span>{{ t('webfig.modals.simple_queue.lbl_disabled') }}</span>
            </label>
          </div>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-cancel" @click="emit('close')">
            {{ t('common.cancel') }}
          </button>
          <button type="submit" class="btn-submit">
            {{ isEditing ? t('common.save_changes') : t('webfig.modals.simple_queue.btn_create') }}
          </button>
        </footer>
      </form>
    </div>
  </div>
</template>

<style scoped>
  .modal-backdrop {
    position: fixed;
    top: 0;
    left: 0;
    width: 100vw;
    height: 100vh;
    background-color: rgba(5, 10, 20, 0.85);
    backdrop-filter: blur(4px);
    display: flex;
    justify-content: center;
    align-items: center;
    z-index: 1000;
    padding: 16px;
    box-sizing: border-box;
  }

  .modal-card {
    background-color: var(--rg-bg-card, #0d1527);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-lg, 12px);
    width: 100%;
    max-width: 600px;
    max-height: 90vh;
    overflow-y: auto;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.6);
    display: flex;
    flex-direction: column;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 16px 20px;
    border-bottom: 1px solid var(--rg-border, #1e293b);
  }

  .modal-title {
    margin: 0;
    font-size: 1.15rem;
    font-weight: 700;
    color: var(--rg-text-primary, #f8fafc);
  }

  .modal-subtitle {
    margin: 4px 0 0 0;
    font-size: 0.82rem;
    color: var(--rg-text-secondary, #94a3b8);
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary, #94a3b8);
    font-size: 1.25rem;
    cursor: pointer;
    line-height: 1;
    padding: 4px;
  }

  .btn-close:hover {
    color: var(--rg-text-primary, #f8fafc);
  }

  .modal-form {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }

  .form-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
  }

  .form-group--full {
    grid-column: 1 / -1;
  }

  .form-label {
    display: block;
    margin-bottom: 6px;
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--rg-text-secondary, #94a3b8);
  }

  .form-input {
    width: 100%;
    padding: 8px 12px;
    background-color: var(--rg-bg-input, #090e1a);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-md, 8px);
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.9rem;
    box-sizing: border-box;
    transition: border-color 0.2s;
  }

  .form-input:focus {
    outline: none;
    border-color: var(--rg-accent-cyan, #00d2ff);
  }

  .font-tabular {
    font-family: monospace;
  }

  .presets-toolbar {
    margin-top: 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .presets-label {
    font-size: 0.78rem;
    color: var(--rg-text-secondary, #94a3b8);
  }

  .presets-buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .btn-preset {
    padding: 4px 10px;
    font-size: 0.78rem;
    font-family: monospace;
    background-color: rgba(255, 255, 255, 0.04);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-sm, 4px);
    color: var(--rg-text-primary, #f8fafc);
    cursor: pointer;
    transition: all 0.2s;
  }

  .btn-preset:hover {
    border-color: var(--rg-accent-cyan, #00d2ff);
    color: var(--rg-accent-cyan, #00d2ff);
  }

  .btn-preset--active {
    background-color: rgba(0, 210, 255, 0.15);
    border-color: var(--rg-accent-cyan, #00d2ff);
    color: var(--rg-accent-cyan, #00d2ff);
    font-weight: 700;
  }

  .btn-toggle-advanced {
    background: transparent;
    border: none;
    color: var(--rg-accent-cyan, #00d2ff);
    font-size: 0.82rem;
    cursor: pointer;
    padding: 0;
    text-align: left;
  }

  .btn-toggle-advanced:hover {
    text-decoration: underline;
  }

  .checkbox-label {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.85rem;
    color: var(--rg-text-secondary, #94a3b8);
    cursor: pointer;
  }

  .form-checkbox {
    width: 16px;
    height: 16px;
    accent-color: var(--rg-accent-cyan, #00d2ff);
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--rg-border, #1e293b);
  }

  .btn-cancel {
    padding: 8px 16px;
    background-color: transparent;
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-md, 8px);
    color: var(--rg-text-secondary, #94a3b8);
    font-weight: 600;
    cursor: pointer;
  }

  .btn-cancel:hover {
    background-color: rgba(255, 255, 255, 0.05);
  }

  .btn-submit {
    padding: 8px 20px;
    background: linear-gradient(135deg, #00d2ff, #0077b6);
    border: none;
    border-radius: var(--rg-radius-md, 8px);
    color: #ffffff;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(0, 210, 255, 0.3);
  }

  .btn-submit:hover {
    filter: brightness(1.1);
  }

  @media (max-width: 600px) {
    .form-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
