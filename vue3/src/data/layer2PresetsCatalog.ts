// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { useI18n, type SupportedLocale } from '@/composables/useI18n';

export interface Layer2TemplatePreset {
  id: string;
  label: string;
  description: string;
  values: Record<string, unknown>;
}

/**
 * Catálogo de plantillas rápidas en 1 clic por submenú de Capa 2 (Spec 54 — 27.16.7).
 */
export const LAYER2_PRESETS_CATALOG: Record<string, Layer2TemplatePreset[]> = {
  certificate: [
    {
      id: 'cert-ca-root',
      label: '🏛️ CA Interna Corporativa (RSA 4096 / 10 años)',
      description: 'Autoridad Certificadora raíz para túneles IPSec y API-SSL.',
      values: {
        name: 'rosgrid-corp-ca',
        'common-name': 'RoSGrid Root CA',
        'key-type': 'rsa',
        'key-size': '4096',
        'days-valid': 3650,
        trusted: true,
      },
    },
    {
      id: 'cert-api-ssl-node',
      label: '🔒 Certificado Nodo API-SSL (ECDSA P-256 / 1 año)',
      description: 'Certificado de servidor ligero para gestión REST HTTPS Zero-Trust.',
      values: {
        name: 'node-api-ssl',
        'common-name': 'router.noc.internal',
        'key-type': 'prime256v1',
        'days-valid': 365,
        trusted: true,
      },
    },
  ],
  'snmp/community': [
    {
      id: 'snmp-v3-aes-sha',
      label: '🛡️ SNMPv3 Privado (AES-128 + SHA1 Solo Lectura)',
      description: 'Perfil endurecido para monitoreo NOC sin exponer cadenas en texto plano.',
      values: {
        name: 'noc-v3-ro',
        addresses: '10.255.0.0/24',
        security: 'private',
        'read-access': true,
        'write-access': false,
        'authentication-protocol': 'SHA1',
        'encryption-protocol': 'AES',
      },
    },
  ],
  'mpls/interface': [
    {
      id: 'mpls-jumbo-core',
      label: '🚀 Enlace Core MPLS (MTU 1530)',
      description: 'Interfaz MPLS habilitada con margen para etiquetas VPLS/L3VPN.',
      values: {
        interface: 'ether1',
        'mpls-mtu': 1530,
        disabled: false,
      },
    },
  ],
  'ip/ipsec/profile': [
    {
      id: 'ipsec-ikev2-gcm',
      label: '🔐 Perfil IKEv2 Suite-B (SHA256 + AES-256 + modp2048)',
      description: 'Fase 1 endurecida compatible con sitios corporativos y nube.',
      values: {
        name: 'noc-ike2-profile',
        'hash-algorithm': 'sha256',
        'enc-algorithm': 'aes-256',
        'dh-group': 'modp2048',
        lifetime: '8h',
        'nat-traversal': true,
      },
    },
  ],
  container: [
    {
      id: 'container-netshoot',
      label: '🐳 Sonda Diagnóstica Alpine Netshoot',
      description: 'Contenedor OCI aislado en veth para pruebas de red desde el router.',
      values: {
        'remote-image': 'nicolaka/netshoot:latest',
        interface: 'veth1',
        'root-dir': 'disk1/netshoot',
        'start-on-boot': false,
        logging: true,
      },
    },
  ],
};

const PRESET_TRANSLATIONS_EN: Record<string, { label: string; description: string }> = {
  'cert-ca-root': {
    label: '🏛️ Corporate Internal Root CA (RSA 4096 / 10 years)',
    description: 'Root Certificate Authority for IPSec tunnels and API-SSL.',
  },
  'cert-api-ssl-node': {
    label: '🔒 API-SSL Node Certificate (ECDSA P-256 / 1 year)',
    description: 'Lightweight server certificate for Zero-Trust REST HTTPS management.',
  },
  'snmp-v3-aes-sha': {
    label: '🛡️ Private SNMPv3 (AES-128 + SHA1 Read-Only)',
    description: 'Hardened profile for NOC monitoring without cleartext community strings.',
  },
  'mpls-jumbo-core': {
    label: '🚀 MPLS Core Link (MTU 1530)',
    description: 'MPLS-enabled interface with headroom for VPLS/L3VPN labels.',
  },
  'ipsec-ikev2-gcm': {
    label: '🔐 Suite-B IKEv2 Profile (SHA256 + AES-256 + modp2048)',
    description: 'Hardened Phase 1 profile compatible with corporate sites and cloud gateways.',
  },
  'container-netshoot': {
    label: '🐳 Alpine Netshoot Diagnostic Probe',
    description: 'Isolated OCI container on veth for network troubleshooting from the router.',
  },
};

export const LAYER2_PRESETS_CATALOG_EN: Record<string, Layer2TemplatePreset[]> = Object.fromEntries(
  Object.entries(LAYER2_PRESETS_CATALOG).map(([rosPath, items]) => [
    rosPath,
    items.map((preset) => {
      // eslint-disable-next-line security/detect-object-injection
      const enMeta = PRESET_TRANSLATIONS_EN[preset.id];
      return enMeta ? { ...preset, label: enMeta.label, description: enMeta.description } : preset;
    }),
  ]),
);

export function getPresetsForRosPath(
  rosPath: string,
  locale?: SupportedLocale,
): Layer2TemplatePreset[] {
  const clean = rosPath.replace(/^\/+|\/+$/g, '');
  const activeLocale = locale ?? useI18n().currentLocale.value;
  const catalog = activeLocale === 'en' ? LAYER2_PRESETS_CATALOG_EN : LAYER2_PRESETS_CATALOG;
  const found = Object.entries(catalog).find(([k]) => k === clean);
  return found ? found[1] : [];
}
