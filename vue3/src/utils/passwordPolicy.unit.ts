// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect } from 'vitest';
import { MIN_STIG_PASSWORD_LENGTH, validateStigPassword } from './passwordPolicy';

describe('passwordPolicy.ts — Validación DISA STIG V6R5 (min 15 + 4 clases)', () => {
  it('rechaza contraseñas menores a 15 caracteres', () => {
    expect(MIN_STIG_PASSWORD_LENGTH).toBe(15);
    const shortRes = validateStigPassword('Abc123!@#def45');
    expect(shortRes.valid).toBe(false);
    expect(shortRes.reasonKey).toBe('password_policy.err_min_length');
  });

  it('rechaza contraseñas de 15+ caracteres cuando falta alguna de las 4 clases', () => {
    // Sin mayúsculas
    expect(validateStigPassword('alllowercase1234!').valid).toBe(false);
    // Sin minúsculas
    expect(validateStigPassword('ALLUPPERCASE1234!').valid).toBe(false);
    // Sin dígitos
    expect(validateStigPassword('NoDigitsHereAtAll!').valid).toBe(false);
    // Sin caracteres especiales
    const noSpecial = validateStigPassword('OnlyLettersDigits15');
    expect(noSpecial.valid).toBe(false);
    expect(noSpecial.reasonKey).toBe('password_policy.err_complexity');
  });

  it('acepta contraseñas válidas de exactamente 15 o más caracteres con las 4 clases', () => {
    const exact15 = validateStigPassword('Abcdefghijk12!@');
    expect(exact15.valid).toBe(true);
    expect(exact15.reasonKey).toBe('');

    const longer = validateStigPassword('RoSGrid-STIG-2026!');
    expect(longer.valid).toBe(true);
  });
});
