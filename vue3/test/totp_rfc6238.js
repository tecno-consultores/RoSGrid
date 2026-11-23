/* global Java, java, javax */
/* eslint-disable @typescript-eslint/no-unused-vars, security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
// Generador TOTP RFC 6238 (HMAC-SHA1 Base32) puro sobre Java/GraalJS para flujos 2FA E2E.

function generateTotp(base32Secret) {
  var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
  var bits = '';
  for (var i = 0; i < clean.length; i++) {
    var val = alphabet.indexOf(clean.charAt(i));
    bits += ('00000' + val.toString(2)).slice(-5);
  }
  var keyLen = Math.floor(bits.length / 8);
  var ByteArray = Java.type('byte[]');
  var keyBytes = new ByteArray(keyLen);
  for (var j = 0; j < keyLen; j++) {
    var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2);
    keyBytes[j] = b > 127 ? b - 256 : b;
  }
  var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
  var bb = java.nio.ByteBuffer.allocate(8);
  bb.putLong(counter);
  var mac = javax.crypto.Mac.getInstance('HmacSHA1');
  mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
  var hash = mac.doFinal(bb.array());
  var offset = hash[hash.length - 1] & 0x0f;
  var bin = ((hash[offset] & 0x7f) << 24)
    | ((hash[offset + 1] & 0xff) << 16)
    | ((hash[offset + 2] & 0xff) << 8)
    | (hash[offset + 3] & 0xff);
  var otp = String(bin % 1000000);
  while (otp.length < 6) otp = '0' + otp;
  return otp;
}
