// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

export const MIN_STIG_PASSWORD_LENGTH = 15;

export interface StigPasswordValidationResult {
  valid: boolean;
  reasonKey: string;
  fallbackMessage: string;
}

/**
 * Valida longitud y complejidad según DISA ASD STIG V6R5 (V-222536..V-222540)
 * y OWASP 4.3.7, en paridad estricta con backend validate_stig_password_complexity.
 */
export function validateStigPassword(password: string): StigPasswordValidationResult {
  if (typeof password !== 'string' || password.length < MIN_STIG_PASSWORD_LENGTH) {
    return {
      valid: false,
      reasonKey: 'password_policy.err_min_length',
      fallbackMessage: `La contraseña debe tener al menos ${MIN_STIG_PASSWORD_LENGTH} caracteres (DISA STIG V-222536).`,
    };
  }

  const hasUpper = /\p{Lu}/u.test(password);
  const hasLower = /\p{Ll}/u.test(password);
  const hasDigit = /\p{Nd}/u.test(password);
  const hasSpecial = /[^\p{L}\p{N}]/u.test(password);

  if (!hasUpper || !hasLower || !hasDigit || !hasSpecial) {
    return {
      valid: false,
      reasonKey: 'password_policy.err_complexity',
      fallbackMessage:
        'La contraseña debe incluir mayúsculas, minúsculas, números y caracteres especiales (DISA STIG V-222537..V-222540).',
    };
  }

  return {
    valid: true,
    reasonKey: '',
    fallbackMessage: '',
  };
}
