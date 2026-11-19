// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach } from 'vitest';
import { getPresetsForRosPath } from './layer2PresetsCatalog';
import { useI18n } from '@/composables/useI18n';

describe('layer2PresetsCatalog — Presets Bilingües de Capa 2', () => {
  beforeEach(() => {
    useI18n().setLocale('es');
  });

  it('retorna presets en español e inglés según currentLocale y tolera barras iniciales/finales', () => {
    const esCerts = getPresetsForRosPath('/certificate/');
    expect(esCerts.length).toBeGreaterThanOrEqual(2);
    expect(esCerts[0].label).toContain('CA Interna Corporativa');

    useI18n().setLocale('en');
    const enCerts = getPresetsForRosPath('certificate');
    expect(enCerts.length).toBe(esCerts.length);
    expect(enCerts[0].label).toContain('Corporate Internal Root CA');
    expect(enCerts[0].values).toEqual(esCerts[0].values);

    expect(getPresetsForRosPath('non/existent', 'en')).toEqual([]);
  });
});
