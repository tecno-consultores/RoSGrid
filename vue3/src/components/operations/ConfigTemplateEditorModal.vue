<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection */
  import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
  import { http } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  export interface TemplateVariable {
    key: string;
    label: string;
    default_val?: string;
    var_type?: string;
  }

  export interface TemplateStep {
    method: 'PATCH' | 'POST' | 'PUT' | 'DELETE' | 'GET';
    endpoint: string;
    payload?: Record<string, string | number | boolean>;
    cli_command?: string;
  }

  export interface TemplateItem {
    id?: string;
    name: string;
    category: string;
    description: string;
    variables_schema: TemplateVariable[];
    rest_steps_template: TemplateStep[];
    requires_safemode: boolean;
  }

  import { PREDEFINED_TEMPLATES } from './templatePresets';

  const props = defineProps<{
    isOpen: boolean;
    templateToEdit?: TemplateItem | null;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'saved', template: TemplateItem): void;
  }>();

  const isEditing = computed(() => Boolean(props.templateToEdit?.id));

  // Estado del formulario
  const name = ref('');
  const category = ref('NETWORK');
  const description = ref('');
  const requiresSafemode = ref(true);
  const variables = ref<TemplateVariable[]>([]);
  const steps = ref<TemplateStep[]>([]);
  const stepJsonDrafts = ref<string[]>([]);
  const stepJsonErrors = ref<string[]>([]);
  const rawJsonMode = ref(false);
  const rawJsonText = ref('');
  const selectedPresetKey = ref('');

  // Pestaña activa del modal
  const activeTab = ref<'general' | 'variables' | 'steps' | 'preview'>('general');

  // Estado de envío y feedback
  const isSubmitting = ref(false);
  const errorMessage = ref('');
  const successMessage = ref('');
  const dryRunPreview = ref<string>('');

  const categories = computed(() => [
    { value: 'NETWORK', label: t('bulk_ops.template_editor_modal.cat_network') },
    { value: 'SYSTEM', label: t('bulk_ops.template_editor_modal.cat_system') },
    { value: 'SECURITY', label: t('bulk_ops.template_editor_modal.cat_security') },
    { value: 'ROUTING', label: t('bulk_ops.template_editor_modal.cat_routing') },
    { value: 'MAINTENANCE', label: t('bulk_ops.template_editor_modal.cat_maintenance') },
    { value: 'CUSTOM', label: t('bulk_ops.template_editor_modal.cat_custom') },
  ]);

  function formatStepPayloadDraft(payload: TemplateStep['payload']): string {
    if (payload === undefined || payload === null) return '{}';
    return typeof payload === 'object' ? JSON.stringify(payload, null, 2) : String(payload);
  }

  function syncDraftsFromSteps() {
    stepJsonDrafts.value = steps.value.map((st) => formatStepPayloadDraft(st.payload));
    stepJsonErrors.value = steps.value.map(() => '');
  }

  function loadPredefinedPreset(presetKey: string) {
    selectedPresetKey.value = presetKey;
    const preset = PREDEFINED_TEMPLATES.find((p) => p.name === presetKey);
    if (!preset) return;

    name.value = preset.name;
    category.value = preset.category;
    description.value = preset.description;
    requiresSafemode.value = preset.requires_safemode;
    variables.value = JSON.parse(JSON.stringify(preset.variables_schema));
    steps.value = JSON.parse(JSON.stringify(preset.rest_steps_template));
    syncDraftsFromSteps();
    rawJsonText.value = JSON.stringify(steps.value, null, 2);
    errorMessage.value = '';
    successMessage.value = t('bulk_ops.template_editor_modal.msg_preset_loaded', {
      name: preset.name,
    });
    updatePreview();
  }

  function resetForm() {
    selectedPresetKey.value = '';
    if (props.templateToEdit) {
      name.value = props.templateToEdit.name || '';
      category.value = props.templateToEdit.category || 'NETWORK';
      description.value = props.templateToEdit.description || '';
      requiresSafemode.value = props.templateToEdit.requires_safemode ?? true;
      variables.value = JSON.parse(JSON.stringify(props.templateToEdit.variables_schema || []));
      steps.value = JSON.parse(JSON.stringify(props.templateToEdit.rest_steps_template || []));
    } else {
      name.value = '';
      category.value = 'NETWORK';
      description.value = '';
      requiresSafemode.value = true;
      variables.value = [
        {
          key: 'param_valor',
          label: t('bulk_ops.template_editor_modal.default_param_label'),
          default_val: '',
          var_type: 'string',
        },
      ];
      steps.value = [
        { method: 'PATCH', endpoint: 'ip/dns', payload: { servers: '{{ param_valor }}' } },
      ];
    }
    syncDraftsFromSteps();
    rawJsonText.value = JSON.stringify(steps.value, null, 2);
    rawJsonMode.value = false;
    errorMessage.value = '';
    successMessage.value = '';
    activeTab.value = 'general';
    updatePreview();
  }

  watch(
    () => props.isOpen,
    (open) => {
      if (open) resetForm();
    },
    { immediate: true },
  );

  function formatName(val: string) {
    name.value = val
      .toUpperCase()
      .replace(/\s+/g, '_')
      .replace(/[^A-Z0-9_-]/g, '');
  }

  function addVariable() {
    const nextNum = variables.value.length + 1;
    variables.value.push({
      key: `var_${nextNum}`,
      label: t('bulk_ops.template_editor_modal.default_var_label', { n: nextNum }),
      default_val: '',
      var_type: 'string',
    });
    updatePreview();
  }

  function removeVariable(index: number) {
    variables.value.splice(index, 1);
    updatePreview();
  }

  function addStep() {
    steps.value.push({
      method: 'PATCH',
      endpoint: 'ip/dns',
      payload: {},
    });
    stepJsonDrafts.value.push('{}');
    stepJsonErrors.value.push('');
    syncStepsToRaw();
    updatePreview();
  }

  function removeStep(index: number) {
    steps.value.splice(index, 1);
    stepJsonDrafts.value.splice(index, 1);
    stepJsonErrors.value.splice(index, 1);
    syncStepsToRaw();
    updatePreview();
  }

  function onStepPayloadInput(index: number, rawValue: string) {
    stepJsonDrafts.value[index] = rawValue;
    const trimmed = rawValue.trim();
    if (!trimmed) {
      steps.value[index].payload = {};
      stepJsonErrors.value[index] = '';
      syncStepsToRaw();
      updatePreview();
      return;
    }
    try {
      const parsed = JSON.parse(rawValue);
      if (parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)) {
        steps.value[index].payload = parsed as Record<string, string | number | boolean>;
        stepJsonErrors.value[index] = '';
        syncStepsToRaw();
        updatePreview();
      } else {
        stepJsonErrors.value[index] = t('bulk_ops.template_editor_modal.err_step_json_obj');
      }
    } catch {
      stepJsonErrors.value[index] = t('bulk_ops.template_editor_modal.err_step_json_syntax');
    }
  }

  function syncStepsToRaw() {
    rawJsonText.value = JSON.stringify(steps.value, null, 2);
  }

  function renderDryRunPreview() {
    const varsMap: Record<string, string> = {};
    variables.value.forEach((v) => {
      varsMap[v.key] = v.default_val || `[VALOR_${v.key.toUpperCase()}]`;
    });

    let renderedStr = JSON.stringify(steps.value, null, 2);
    Object.keys(varsMap).forEach((k) => {
      const val = varsMap[k];
      renderedStr = renderedStr.split(`{{ ${k} }}`).join(val);
      renderedStr = renderedStr.split(`{{${k}}}`).join(val);
    });

    dryRunPreview.value = renderedStr;
  }

  function syncRawToSteps() {
    try {
      const parsed = JSON.parse(rawJsonText.value);
      if (Array.isArray(parsed)) {
        steps.value = parsed;
        syncDraftsFromSteps();
        errorMessage.value = '';
      } else {
        errorMessage.value = t('bulk_ops.template_editor_modal.err_raw_json_array');
      }
    } catch {
      errorMessage.value = t('bulk_ops.template_editor_modal.err_raw_json_syntax');
    }
    renderDryRunPreview();
  }

  function updatePreview() {
    if (rawJsonMode.value) {
      syncRawToSteps();
      return;
    }
    renderDryRunPreview();
  }

  async function handleSave() {
    errorMessage.value = '';
    successMessage.value = '';

    const cleanName = name.value.trim().toUpperCase();
    if (!cleanName) {
      errorMessage.value = t('bulk_ops.template_editor_modal.err_name_required');
      activeTab.value = 'general';
      return;
    }
    if (!description.value.trim()) {
      errorMessage.value = t('bulk_ops.template_editor_modal.err_desc_required');
      activeTab.value = 'general';
      return;
    }

    if (rawJsonMode.value) {
      syncRawToSteps();
      if (errorMessage.value) return;
    } else if (stepJsonErrors.value.some(Boolean)) {
      errorMessage.value = t('bulk_ops.template_editor_modal.err_fix_step_json');
      activeTab.value = 'steps';
      return;
    }

    if (steps.value.length === 0) {
      errorMessage.value = t('bulk_ops.template_editor_modal.err_min_one_step');
      activeTab.value = 'steps';
      return;
    }

    const payload = {
      name: cleanName,
      category: category.value,
      description: description.value.trim(),
      variables_schema: variables.value,
      rest_steps_template: steps.value,
      requires_safemode: requiresSafemode.value,
    };

    try {
      isSubmitting.value = true;
      if (isEditing.value && props.templateToEdit?.id) {
        const res = await http.put<TemplateItem>(
          `/api/v1/operations/templates/${props.templateToEdit.id}`,
          payload,
        );
        successMessage.value = t('bulk_ops.template_editor_modal.msg_updated');
        emit('saved', res.data);
      } else {
        const res = await http.post<TemplateItem>('/api/v1/operations/templates', payload);
        successMessage.value = t('bulk_ops.template_editor_modal.msg_created');
        emit('saved', res.data);
      }
      setManagedTimeout(() => {
        emit('close');
      }, 700);
    } catch (err: unknown) {
      const errorObj = err as {
        detail?: string;
        response?: { data?: { detail?: string } };
        message?: string;
      };
      errorMessage.value =
        errorObj.detail ||
        errorObj.response?.data?.detail ||
        errorObj.message ||
        t('bulk_ops.template_editor_modal.err_save');
    } finally {
      isSubmitting.value = false;
    }
  }

  function handleClose() {
    emit('close');
  }

  function handleEscapeKey(event: KeyboardEvent) {
    if (event.key === 'Escape' && props.isOpen && !isSubmitting.value) {
      handleClose();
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
  <div
    v-if="isOpen"
    class="modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="template-editor-title"
    @click.self="handleClose"
  >
    <div class="modal-card">
      <header class="modal-header">
        <h2 id="template-editor-title" class="modal-title">
          <span class="icon" aria-hidden="true">⚡</span>
          {{
            isEditing
              ? t('bulk_ops.template_editor_modal.title_edit')
              : t('bulk_ops.template_editor_modal.title_new')
          }}
        </h2>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('bulk_ops.template_editor_modal.close_aria')"
          @click="handleClose"
        >
          ✕
        </button>
      </header>

      <!-- Pestañas de Navegación del Editor -->
      <nav class="modal-tabs" :aria-label="t('bulk_ops.template_editor_modal.tabs_aria')">
        <button
          type="button"
          class="tab-btn"
          :class="{ 'tab-btn--active': activeTab === 'general' }"
          @click="activeTab = 'general'"
        >
          {{ t('bulk_ops.template_editor_modal.tab_general') }}
        </button>
        <button
          type="button"
          class="tab-btn"
          :class="{ 'tab-btn--active': activeTab === 'variables' }"
          @click="activeTab = 'variables'"
        >
          {{ t('bulk_ops.template_editor_modal.tab_variables', { count: variables.length }) }}
        </button>
        <button
          type="button"
          class="tab-btn"
          :class="{ 'tab-btn--active': activeTab === 'steps' }"
          @click="activeTab = 'steps'"
        >
          {{ t('bulk_ops.template_editor_modal.tab_steps', { count: steps.length }) }}
        </button>
        <button
          type="button"
          class="tab-btn"
          :class="{ 'tab-btn--active': activeTab === 'preview' }"
          @click="
            () => {
              activeTab = 'preview';
              updatePreview();
            }
          "
        >
          {{ t('bulk_ops.template_editor_modal.tab_preview') }}
        </button>
      </nav>

      <div class="modal-body">
        <!-- Feedback -->
        <div v-if="errorMessage" class="alert alert--error" role="alert">
          <span class="alert-icon" aria-hidden="true">⚠️</span>
          <span>{{ errorMessage }}</span>
        </div>
        <div v-if="successMessage" class="alert alert--success" role="status">
          <span class="alert-icon" aria-hidden="true">✅</span>
          <span>{{ successMessage }}</span>
        </div>

        <!-- Pestaña 1: General -->
        <div v-show="activeTab === 'general'" class="tab-pane">
          <!-- Selector de Plantilla Predefinida del Sistema -->
          <div class="preset-card">
            <div class="preset-card-header">
              <span class="preset-badge">{{
                t('bulk_ops.template_editor_modal.preset_badge')
              }}</span>
              <span class="preset-hint">{{ t('bulk_ops.template_editor_modal.preset_hint') }}</span>
            </div>
            <div class="preset-selector-row">
              <label for="preset-select" class="form-label mb-0 font-bold">{{
                t('bulk_ops.template_editor_modal.lbl_load_preset')
              }}</label>
              <select
                id="preset-select"
                v-model="selectedPresetKey"
                class="form-control form-select-preset"
                :aria-label="t('bulk_ops.template_editor_modal.aria_load_preset')"
                @change="loadPredefinedPreset(($event.target as HTMLSelectElement).value)"
              >
                <option value="">
                  {{ t('bulk_ops.template_editor_modal.opt_select_preset') }}
                </option>
                <option value="CLIENTE_NTP">
                  {{ t('bulk_ops.template_editor_modal.preset_ntp') }}
                </option>
                <option value="DNS_CORPORATIVO_RESILIENTE">
                  {{ t('bulk_ops.template_editor_modal.preset_dns') }}
                </option>
                <option value="SNMP_V2C_MONITOREO_NOC">
                  {{ t('bulk_ops.template_editor_modal.preset_snmp') }}
                </option>
                <option value="SYSLOG_CENTRALIZADO_ROSGRID">
                  {{ t('bulk_ops.template_editor_modal.preset_syslog') }}
                </option>
              </select>
            </div>
          </div>

          <div class="form-group">
            <label for="tpl-name" class="form-label">
              {{ t('bulk_ops.template_editor_modal.lbl_tpl_name') }}
              <span class="required">*</span>
            </label>
            <input
              id="tpl-name"
              v-model="name"
              type="text"
              class="form-control"
              :placeholder="t('bulk_ops.template_editor_modal.ph_tpl_name')"
              maxlength="120"
              @input="formatName(($event.target as HTMLInputElement).value)"
            />
            <span class="help-text">{{ t('bulk_ops.template_editor_modal.help_tpl_name') }}</span>
          </div>

          <div class="form-row">
            <div class="form-group flex-1">
              <label for="tpl-category" class="form-label">{{
                t('bulk_ops.template_editor_modal.lbl_category')
              }}</label>
              <select id="tpl-category" v-model="category" class="form-control">
                <option v-for="cat in categories" :key="cat.value" :value="cat.value">
                  {{ cat.label }}
                </option>
              </select>
            </div>

            <div class="form-group flex-1 checkbox-group">
              <label class="checkbox-label">
                <input v-model="requiresSafemode" type="checkbox" class="form-checkbox" />
                <span class="checkbox-text">
                  <strong>{{ t('bulk_ops.template_editor_modal.safemode_strong') }}</strong>
                  {{ t('bulk_ops.template_editor_modal.safemode_desc') }}
                </span>
              </label>
            </div>
          </div>

          <div class="form-group">
            <label for="tpl-desc" class="form-label">
              {{ t('bulk_ops.template_editor_modal.lbl_description') }}
              <span class="required">*</span>
            </label>
            <textarea
              id="tpl-desc"
              v-model="description"
              class="form-control textarea"
              rows="3"
              :placeholder="t('bulk_ops.template_editor_modal.ph_description')"
            ></textarea>
          </div>
        </div>

        <!-- Pestaña 2: Variables -->
        <div v-show="activeTab === 'variables'" class="tab-pane">
          <div class="pane-header-row">
            <div>
              <h3 class="pane-title">{{ t('bulk_ops.template_editor_modal.vars_title') }}</h3>
              <p class="pane-subtitle">
                {{ t('bulk_ops.template_editor_modal.vars_subtitle') }}
              </p>
            </div>
            <button type="button" class="btn-secondary-sm" @click="addVariable">
              {{ t('bulk_ops.template_editor_modal.btn_add_var') }}
            </button>
          </div>

          <div class="variables-list">
            <div v-for="(v, idx) in variables" :key="idx" class="var-item-card">
              <div class="var-field flex-2">
                <label :for="'var-key-' + idx" class="var-label"
                  >{{ t('bulk_ops.template_editor_modal.lbl_var_key') }} &#123;&#123;
                  {{ v.key }} &#125;&#125;:</label
                >
                <input
                  :id="'var-key-' + idx"
                  v-model="v.key"
                  type="text"
                  class="form-control form-control--mono"
                  :placeholder="t('bulk_ops.template_editor_modal.ph_var_key')"
                  @input="updatePreview"
                />
              </div>

              <div class="var-field flex-3">
                <label :for="'var-label-' + idx" class="var-label">{{
                  t('bulk_ops.template_editor_modal.lbl_var_label')
                }}</label>
                <input
                  :id="'var-label-' + idx"
                  v-model="v.label"
                  type="text"
                  class="form-control"
                  :placeholder="t('bulk_ops.template_editor_modal.ph_var_label')"
                />
              </div>

              <div class="var-field flex-2">
                <label :for="'var-def-' + idx" class="var-label">{{
                  t('bulk_ops.template_editor_modal.lbl_var_default')
                }}</label>
                <input
                  :id="'var-def-' + idx"
                  v-model="v.default_val"
                  type="text"
                  class="form-control form-control--mono"
                  :placeholder="t('bulk_ops.template_editor_modal.ph_var_default')"
                  @input="updatePreview"
                />
              </div>

              <button
                type="button"
                class="btn-icon-danger"
                :title="t('bulk_ops.template_editor_modal.aria_remove_var')"
                :aria-label="t('bulk_ops.template_editor_modal.aria_remove_var')"
                @click="removeVariable(idx)"
              >
                🗑️
              </button>
            </div>
          </div>
        </div>

        <!-- Pestaña 3: Pasos de Ejecución -->
        <div v-show="activeTab === 'steps'" class="tab-pane">
          <div class="pane-header-row">
            <div>
              <h3 class="pane-title">{{ t('bulk_ops.template_editor_modal.steps_title') }}</h3>
              <p class="pane-subtitle">
                {{ t('bulk_ops.template_editor_modal.steps_subtitle') }}
              </p>
            </div>
            <div class="pane-actions">
              <button
                type="button"
                class="btn-toggle-mode"
                @click="
                  rawJsonMode = !rawJsonMode;
                  if (!rawJsonMode) syncRawToSteps();
                  else syncStepsToRaw();
                "
              >
                {{ rawJsonMode ? t('bulk_ops.template_editor_modal.mode_visual') : '{ } JSON' }}
              </button>
              <button v-if="!rawJsonMode" type="button" class="btn-secondary-sm" @click="addStep">
                {{ t('bulk_ops.template_editor_modal.btn_add_step') }}
              </button>
            </div>
          </div>

          <!-- Modo JSON Crudo -->
          <div v-if="rawJsonMode" class="raw-json-container">
            <label for="tpl-raw-json" class="form-label">{{
              t('bulk_ops.template_editor_modal.lbl_raw_json')
            }}</label>
            <textarea
              id="tpl-raw-json"
              v-model="rawJsonText"
              class="form-control textarea mono-editor"
              rows="10"
              :aria-label="t('bulk_ops.template_editor_modal.aria_raw_json')"
              placeholder="[ { 'method': 'PATCH', 'endpoint': 'ip/dns', 'payload': { ... } } ]"
              @input="updatePreview"
            ></textarea>
            <span class="help-text">{{ t('bulk_ops.template_editor_modal.help_raw_json') }}</span>
          </div>

          <!-- Modo Estructurado Visual -->
          <div v-else class="steps-list">
            <div v-for="(st, idx) in steps" :key="idx" class="step-card">
              <div class="step-card-header">
                <span class="step-number">{{
                  t('bulk_ops.template_editor_modal.step_number', { n: idx + 1 })
                }}</span>
                <button
                  type="button"
                  class="btn-icon-danger"
                  :title="t('bulk_ops.template_editor_modal.title_remove_step')"
                  :aria-label="t('bulk_ops.template_editor_modal.aria_remove_step', { n: idx + 1 })"
                  @click="removeStep(idx)"
                >
                  🗑️
                </button>
              </div>

              <div class="form-row">
                <div class="form-group flex-1">
                  <label :for="`step-method-${idx}`" class="form-label">{{
                    t('bulk_ops.template_editor_modal.lbl_rest_method')
                  }}</label>
                  <select
                    :id="`step-method-${idx}`"
                    v-model="st.method"
                    class="form-control form-control--mono"
                    @change="
                      syncStepsToRaw();
                      updatePreview();
                    "
                  >
                    <option value="PATCH">
                      {{ t('bulk_ops.template_editor_modal.opt_patch') }}
                    </option>
                    <option value="POST">{{ t('bulk_ops.template_editor_modal.opt_post') }}</option>
                    <option value="PUT">{{ t('bulk_ops.template_editor_modal.opt_put') }}</option>
                    <option value="DELETE">
                      {{ t('bulk_ops.template_editor_modal.opt_delete') }}
                    </option>
                  </select>
                </div>

                <div class="form-group flex-2">
                  <label :for="`step-endpoint-${idx}`" class="form-label">{{
                    t('bulk_ops.template_editor_modal.lbl_endpoint')
                  }}</label>
                  <input
                    :id="`step-endpoint-${idx}`"
                    v-model="st.endpoint"
                    type="text"
                    class="form-control form-control--mono"
                    :placeholder="t('bulk_ops.template_editor_modal.ph_endpoint')"
                    @input="
                      syncStepsToRaw();
                      updatePreview();
                    "
                  />
                </div>
              </div>

              <div class="form-group">
                <label :for="`step-payload-${idx}`" class="form-label">{{
                  t('bulk_ops.template_editor_modal.lbl_payload_json')
                }}</label>
                <textarea
                  :id="`step-payload-${idx}`"
                  :value="stepJsonDrafts[idx] ?? ''"
                  class="form-control textarea mono-editor-sm"
                  :class="{ 'form-control--invalid': Boolean(stepJsonErrors[idx]) }"
                  rows="3"
                  :aria-invalid="Boolean(stepJsonErrors[idx])"
                  placeholder="{ 'servers': '{{ dns_servers }}' }"
                  @input="(e) => onStepPayloadInput(idx, (e.target as HTMLTextAreaElement).value)"
                ></textarea>
                <p v-if="stepJsonErrors[idx]" class="step-json-error" role="alert">
                  ⚠️ {{ stepJsonErrors[idx] }}
                </p>
              </div>
            </div>
          </div>
        </div>

        <!-- Pestaña 4: Dry-Run Previsualizador -->
        <div v-show="activeTab === 'preview'" class="tab-pane">
          <div class="pane-header-row">
            <div>
              <h3 class="pane-title">{{ t('bulk_ops.template_editor_modal.preview_title') }}</h3>
              <p class="pane-subtitle">
                {{ t('bulk_ops.template_editor_modal.preview_subtitle') }}
              </p>
            </div>
            <button type="button" class="btn-secondary-sm" @click="updatePreview">
              {{ t('bulk_ops.template_editor_modal.btn_refresh_preview') }}
            </button>
          </div>

          <pre class="preview-box"><code>{{ dryRunPreview }}</code></pre>
        </div>
      </div>

      <footer class="modal-footer">
        <button type="button" class="btn-secondary" :disabled="isSubmitting" @click="handleClose">
          {{ t('common.cancel') }}
        </button>

        <button type="button" class="btn-primary" :disabled="isSubmitting" @click="handleSave">
          {{
            isSubmitting
              ? t('common.saving')
              : isEditing
                ? t('common.save_changes')
                : t('bulk_ops.template_editor_modal.btn_create_tpl')
          }}
        </button>
      </footer>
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
    background-color: rgba(2, 6, 23, 0.82);
    backdrop-filter: blur(5px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1250;
    padding: 1rem;
  }

  .modal-card {
    background: #0f172a;
    border: 1px solid rgba(0, 240, 255, 0.3);
    border-radius: 8px;
    width: 100%;
    max-width: 820px;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    box-shadow:
      0 16px 40px rgba(0, 0, 0, 0.7),
      0 0 25px rgba(0, 240, 255, 0.15);
  }

  .modal-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 1rem 1.25rem;
    border-bottom: 1px solid rgba(148, 163, 184, 0.15);
    background: rgba(15, 23, 42, 0.95);
  }

  .modal-title {
    margin: 0;
    font-size: 1.15rem;
    font-weight: 700;
    color: #00f0ff;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-family: monospace;
    letter-spacing: 0.5px;
  }

  .btn-close {
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 1.25rem;
    cursor: pointer;
    line-height: 1;
    padding: 0.25rem;
    border-radius: 4px;
    transition:
      color 0.15s,
      background-color 0.15s;
  }

  .btn-close:hover {
    color: #fff;
    background: rgba(239, 68, 68, 0.2);
  }

  .modal-tabs {
    display: flex;
    gap: 2px;
    background: rgba(15, 23, 42, 0.8);
    border-bottom: 1px solid rgba(148, 163, 184, 0.15);
    padding: 0 1rem;
    overflow-x: auto;
  }

  .tab-btn {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: #94a3b8;
    font-size: 0.82rem;
    font-weight: 600;
    font-family: monospace;
    padding: 0.75rem 0.85rem;
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.15s;
  }

  .tab-btn:hover {
    color: #e2e8f0;
  }

  .tab-btn--active {
    color: #00f0ff;
    border-bottom-color: #00f0ff;
    background: rgba(0, 240, 255, 0.05);
  }

  .modal-body {
    padding: 1.25rem;
    overflow-y: auto;
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }

  .tab-pane {
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }

  .pane-header-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
  }

  .pane-title {
    font-size: 0.95rem;
    font-weight: 700;
    color: #f1f5f9;
    margin: 0;
    font-family: monospace;
  }

  .pane-subtitle {
    font-size: 0.78rem;
    color: #94a3b8;
    margin: 2px 0 0 0;
  }

  .pane-actions {
    display: flex;
    gap: 0.5rem;
  }

  .alert {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.6rem 0.85rem;
    border-radius: 4px;
    font-size: 0.85rem;
    font-weight: 500;
  }

  .alert--error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #fca5a5;
  }

  .alert--success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #6ee7b7;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
  }

  .form-row {
    display: flex;
    gap: 0.75rem;
    align-items: flex-end;
    flex-wrap: wrap;
  }

  .flex-1 {
    flex: 1;
    min-width: 160px;
  }
  .flex-2 {
    flex: 2;
    min-width: 180px;
  }
  .flex-3 {
    flex: 3;
    min-width: 200px;
  }

  .form-label {
    font-size: 0.75rem;
    font-weight: 600;
    color: #cbd5e1;
    font-family: monospace;
    text-transform: uppercase;
  }

  .required {
    color: #ef4444;
  }

  .form-control {
    background: #020617;
    border: 1px solid rgba(148, 163, 184, 0.3);
    border-radius: 4px;
    padding: 0.45rem 0.75rem;
    color: #f8fafc;
    font-size: 0.85rem;
    font-family: inherit;
  }

  .form-control--mono {
    font-family: monospace;
  }

  .form-control:focus {
    outline: none;
    border-color: #00f0ff;
    box-shadow: 0 0 8px rgba(0, 240, 255, 0.3);
  }

  .textarea {
    resize: vertical;
    font-family: inherit;
  }

  .mono-editor {
    font-family: monospace;
    font-size: 0.8rem;
    line-height: 1.4;
  }

  .mono-editor-sm {
    font-family: monospace;
    font-size: 0.78rem;
    line-height: 1.35;
  }

  .help-text {
    font-size: 0.7rem;
    color: #64748b;
  }

  .checkbox-group {
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(30, 41, 59, 0.4);
    border: 1px solid rgba(148, 163, 184, 0.2);
    border-radius: 4px;
    padding: 0.5rem 0.75rem;
  }

  .checkbox-label {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    cursor: pointer;
  }

  .form-checkbox {
    accent-color: #00f0ff;
    width: 16px;
    height: 16px;
    cursor: pointer;
  }

  .checkbox-text {
    font-size: 0.78rem;
    color: #cbd5e1;
  }

  .variables-list,
  .steps-list {
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }

  .var-item-card {
    background: rgba(30, 41, 59, 0.45);
    border: 1px solid rgba(148, 163, 184, 0.2);
    border-radius: 6px;
    padding: 0.75rem;
    display: flex;
    align-items: flex-end;
    gap: 0.65rem;
    flex-wrap: wrap;
  }

  .var-field {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }

  .var-label {
    font-size: 0.7rem;
    font-family: monospace;
    color: #94a3b8;
  }

  .step-card {
    background: rgba(15, 23, 42, 0.7);
    border: 1px solid rgba(0, 240, 255, 0.2);
    border-radius: 6px;
    padding: 0.85rem;
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }

  .step-card-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid rgba(148, 163, 184, 0.15);
    padding-bottom: 0.4rem;
  }

  .step-number {
    font-family: monospace;
    font-size: 0.8rem;
    font-weight: 700;
    color: #00f0ff;
  }

  .btn-icon-danger {
    background: transparent;
    border: none;
    cursor: pointer;
    font-size: 0.9rem;
    padding: 0.25rem;
    opacity: 0.75;
    transition: opacity 0.15s;
  }

  .btn-icon-danger:hover {
    opacity: 1;
    transform: scale(1.1);
  }

  .preview-box {
    background: #020617;
    border: 1px solid rgba(0, 240, 255, 0.25);
    border-radius: 6px;
    padding: 1rem;
    font-family: monospace;
    font-size: 0.8rem;
    color: #38bdf8;
    overflow-x: auto;
    max-height: 380px;
  }

  .modal-footer {
    padding: 0.85rem 1.25rem;
    border-top: 1px solid rgba(148, 163, 184, 0.15);
    display: flex;
    justify-content: flex-end;
    gap: 0.75rem;
    background: rgba(15, 23, 42, 0.95);
  }

  .btn-primary {
    background: #00f0ff;
    color: #020617;
    border: none;
    font-weight: 700;
    font-size: 0.85rem;
    padding: 0.5rem 1.2rem;
    border-radius: 4px;
    cursor: pointer;
    font-family: monospace;
    transition:
      background-color 0.15s,
      transform 0.1s;
  }

  .btn-primary:hover:not(:disabled) {
    background: #38bdf8;
    transform: translateY(-1px);
  }

  .btn-primary:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .btn-secondary {
    background: #334155;
    color: #e2e8f0;
    border: none;
    font-size: 0.85rem;
    padding: 0.5rem 1rem;
    border-radius: 4px;
    cursor: pointer;
    font-family: monospace;
  }

  .btn-secondary:hover {
    background: #475569;
  }

  .btn-secondary-sm {
    background: rgba(14, 165, 233, 0.15);
    border: 1px solid rgba(14, 165, 233, 0.4);
    color: #38bdf8;
    padding: 0.35rem 0.75rem;
    border-radius: 4px;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    font-family: monospace;
    transition: all 0.15s;
  }

  .btn-secondary-sm:hover {
    background: rgba(14, 165, 233, 0.25);
    border-color: #38bdf8;
    color: #fff;
  }

  .btn-toggle-mode {
    background: transparent;
    border: 1px solid rgba(148, 163, 184, 0.3);
    color: #cbd5e1;
    padding: 0.35rem 0.65rem;
    border-radius: 4px;
    font-size: 0.75rem;
    font-family: monospace;
    cursor: pointer;
  }

  .btn-toggle-mode:hover {
    border-color: #00f0ff;
    color: #00f0ff;
  }

  .preset-card {
    background: rgba(14, 165, 233, 0.08);
    border: 1px solid rgba(14, 165, 233, 0.35);
    border-radius: 6px;
    padding: 0.85rem 1rem;
    margin-bottom: 1.25rem;
  }

  .preset-card-header {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    margin-bottom: 0.65rem;
  }

  .preset-badge {
    background: rgba(14, 165, 233, 0.25);
    color: #38bdf8;
    font-size: 0.7rem;
    font-weight: 700;
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
    font-family: monospace;
    letter-spacing: 0.05em;
  }

  .preset-hint {
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .preset-selector-row {
    display: flex;
    align-items: center;
    gap: 1rem;
  }

  .form-select-preset {
    flex: 1;
    background: #0f172a;
    border: 1px solid rgba(14, 165, 233, 0.4);
    color: #f8fafc;
    border-radius: 4px;
    padding: 0.5rem 0.75rem;
    font-size: 0.85rem;
    font-family: monospace;
  }

  .form-select-preset:focus {
    border-color: #38bdf8;
    outline: none;
    box-shadow: 0 0 0 2px rgba(14, 165, 233, 0.25);
  }

  .form-control--invalid {
    border-color: #ef4444;
  }

  .step-json-error {
    margin: 0.35rem 0 0 0;
    font-size: 0.78rem;
    color: #fca5a5;
  }
</style>
