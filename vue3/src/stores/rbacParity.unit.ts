// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, beforeEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import {
  CANONICAL_POLICY_ACTIONS,
  CANONICAL_SYSTEM_ROLES,
  ROLE_POLICY_MATRIX,
  useAuthStore,
  type PolicyActionKey,
  type PolicyLevel,
} from './useAuthStore';
import type { SystemRole, UserInfo } from '@/types';

const A: PolicyLevel = 'ALLOW';
const M: PolicyLevel = 'MAKER_CHECKER';
const R: PolicyLevel = 'READ_ONLY';
const D: PolicyLevel = 'DENY';

const EXPECTED_CANONICAL_ROLES: readonly SystemRole[] = [
  'SUPERADMIN_GLOBAL',
  'TENANT_ADMIN',
  'SUPERVISOR',
  'SUPPORT_L3',
  'SUPPORT_L2',
  'SUPPORT_L1',
  'FIELD_TECH',
  'INVENTORY_MANAGER',
  'AUDITOR',
  'NOC_MONITOR',
  'SERVICE_ACCOUNT',
];

const EXPECTED_CANONICAL_ACTIONS: readonly PolicyActionKey[] = [
  'TENANT_MANAGEMENT',
  'USER_MANAGEMENT',
  'VIEW_ACTIVE_SESSIONS_KILLSWITCH',
  'ROUTER_INVENTORY_CSV',
  'REVEAL_VAULT_KEYS',
  'TRIGGER_PASSWORD_ROTATION',
  'SCHEDULE_MAINTENANCE',
  'VIEW_OSM_MAP_NOC_CHARTS',
  'LIVE_DIAGNOSTICS',
  'L1_OPERATIONS',
  'CONFIG_STANDARD_L1',
  'CRITICAL_NETWORK_ACTIONS',
  'REBOOT_SHUTDOWN',
  'WEBFIG_L2_UNIVERSAL',
  'WEBFIG_L2_RPC_COMMANDS',
  'WEBFIG_L2_BULK_OPS',
  'WEBFIG_L2_EXPORT_RSC',
  'MANUAL_BACKUP_DIFF_GIT',
  'RESTORE_BACKUP_CUSTOM_SCRIPT',
  'BULK_ACTIONS_UPGRADE_ROS',
  'APPROVE_MAKER_CHECKER',
  'AUDIT_LOGS_QUERY',
  'IPAM_VRFS_PREFIXES_MGMT',
  'SUBSCRIBERS_QOS_PROVISIONING',
  'FIELD_OPS_OPTICAL_NAP_MGMT',
  'BGP_LOOKING_GLASS_IPFIX',
  'ENTERPRISE_CIS_DRIFT_COMPLIANCE',
  'ENTERPRISE_SDWAN_SLA_ROGUEDHCP',
  'WIFI_CAPSMAN_PROVISIONING',
  'TOPOLOGY_L2_CVE_SYSLOG_MCP',
];

// Snapshot canónico de fastapi/src/rbac/policy_matrix.py (11 roles x 30 acciones)
const BACKEND_POLICY_SNAPSHOT: Record<SystemRole, readonly PolicyLevel[]> = {
  //                1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30
  SUPERADMIN_GLOBAL: [
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
  ],
  TENANT_ADMIN: [
    D,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
  ],
  SUPERVISOR: [
    D,
    R,
    A,
    A,
    D,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    R,
    M,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
  ],
  SUPPORT_L3: [
    D,
    D,
    D,
    A,
    D,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    D,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
    A,
  ],
  SUPPORT_L2: [
    D,
    D,
    D,
    D,
    D,
    D,
    M,
    A,
    A,
    A,
    A,
    M,
    M,
    R,
    M,
    M,
    A,
    A,
    M,
    M,
    D,
    D,
    A,
    A,
    A,
    A,
    R,
    M,
    A,
    A,
  ],
  SUPPORT_L1: [
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    A,
    A,
    A,
    M,
    M,
    M,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    R,
    A,
    R,
    R,
    D,
    R,
    R,
    R,
  ],
  FIELD_TECH: [
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    A,
    A,
    A,
    D,
    D,
    M,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    R,
    R,
    A,
    D,
    D,
    D,
    R,
    R,
  ],
  INVENTORY_MANAGER: [
    D,
    D,
    D,
    A,
    D,
    A,
    A,
    A,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    R,
    A,
    D,
    D,
    D,
    D,
    A,
    D,
    A,
    D,
    D,
    D,
    D,
    R,
  ],
  AUDITOR: [
    D,
    R,
    R,
    D,
    D,
    D,
    D,
    A,
    D,
    D,
    D,
    D,
    D,
    R,
    D,
    D,
    A,
    R,
    D,
    D,
    D,
    A,
    R,
    R,
    R,
    R,
    R,
    R,
    R,
    A,
  ],
  NOC_MONITOR: [
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    A,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    R,
    D,
    R,
    D,
    R,
  ],
  SERVICE_ACCOUNT: [
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    D,
    A,
    A,
    A,
    D,
    D,
    D,
    D,
    D,
    R,
    A,
    D,
    D,
    D,
    D,
    R,
    A,
    D,
    A,
    R,
    D,
    D,
    A,
  ],
};

function makeUser(role: SystemRole): UserInfo {
  return {
    id: `usr-${role.toLowerCase()}`,
    username: `op_${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@rosgrid.local`,
    tenant_id: 'tenant-parity',
    tenant_slug: 'parity',
    role,
    totp_enabled: false,
  };
}

function parseBackendCoreRoles(source: string): string[] {
  const enumBlock = /class SystemRoleEnum\(str, enum\.Enum\):([\s\S]*?)\n\nclass /m.exec(source);
  if (!enumBlock) return [];
  const matches = [...enumBlock[1].matchAll(/^\s+([A-Z0-9_]+)\s*=\s*"([A-Z0-9_]+)"/gm)];
  return matches.map((m) => m[2]);
}

function parseBackendMatrixRows(source: string): Map<string, Map<string, string>> {
  const result = new Map<string, Map<string, string>>();
  const roleRegex = /SystemRoleEnum\.([A-Z0-9_]+):\s*\{([\s\S]*?)\n\s*\},/g;
  const levelMap = new Map<string, string>([
    ['ALLOW', A],
    ['MAKER_CHECKER', M],
    ['READ_ONLY', R],
    ['DENY', D],
  ]);
  for (const roleMatch of source.matchAll(roleRegex)) {
    const roleName = roleMatch[1];
    const body = roleMatch[2];
    const actionsMap = new Map<string, string>();
    for (const actionMatch of body.matchAll(/"([A-Z0-9_]+)":\s*([A-Z_]+),/g)) {
      const mapped = levelMap.get(actionMatch[2]) ?? actionMatch[2];
      actionsMap.set(actionMatch[1], mapped);
    }
    result.set(roleName, actionsMap);
  }
  return result;
}

describe('RBAC Parity — 11 Roles Canónicos × 30 Acciones (Frontend ↔ Backend)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('exporta exactamente los 11 roles canónicos y rechaza aliases heredados (SECURITY_OFFICER, BILLING_ADMIN, GUEST)', () => {
    expect(CANONICAL_SYSTEM_ROLES).toEqual(EXPECTED_CANONICAL_ROLES);
    expect(CANONICAL_SYSTEM_ROLES).toHaveLength(11);

    const matrixRoles = Object.keys(ROLE_POLICY_MATRIX);
    expect(matrixRoles).toEqual(EXPECTED_CANONICAL_ROLES);
    expect(matrixRoles).not.toContain('SECURITY_OFFICER');
    expect(matrixRoles).not.toContain('BILLING_ADMIN');
    expect(matrixRoles).not.toContain('GUEST');
  });

  it('exporta exactamente las 30 acciones canónicas en cada uno de los 11 roles', () => {
    expect(CANONICAL_POLICY_ACTIONS).toEqual(EXPECTED_CANONICAL_ACTIONS);
    expect(CANONICAL_POLICY_ACTIONS).toHaveLength(30);

    const matrixEntries = new Map(Object.entries(ROLE_POLICY_MATRIX));
    for (const role of CANONICAL_SYSTEM_ROLES) {
      const roleObj = matrixEntries.get(role);
      expect(roleObj).toBeDefined();
      const roleEntry = new Map(Object.entries(roleObj!));
      expect([...roleEntry.keys()]).toEqual([...EXPECTED_CANONICAL_ACTIONS]);
    }
  });

  it('mantiene paridad 100% en los 10 roles humanos × 30 acciones entre ROLE_POLICY_MATRIX, canUseUserFeature y Backend POLICY_MATRIX', () => {
    const auth = useAuthStore();
    const humanRoles = CANONICAL_SYSTEM_ROLES.filter((r) => r !== 'SERVICE_ACCOUNT');
    expect(humanRoles).toHaveLength(10);

    const matrixEntries = new Map(Object.entries(ROLE_POLICY_MATRIX));
    const snapshotEntries = new Map(Object.entries(BACKEND_POLICY_SNAPSHOT));

    for (const role of humanRoles) {
      const expectedRow = snapshotEntries.get(role);
      expect(expectedRow).toHaveLength(30);
      const roleObj = matrixEntries.get(role);
      expect(roleObj).toBeDefined();
      const roleEntry = new Map(Object.entries(roleObj!));
      auth.setAuth(makeUser(role));

      EXPECTED_CANONICAL_ACTIONS.forEach((action, idx) => {
        const expectedLevel = expectedRow!.at(idx);
        expect(roleEntry.get(action)).toBe(expectedLevel);
        expect(auth.canUseUserFeature(action, false)).toBe(expectedLevel !== D);
        expect(auth.canUseUserFeature(action, true)).toBe(
          expectedLevel === A || expectedLevel === M,
        );
      });
    }
  });

  it('deniega todas las 30 acciones de UI para SERVICE_ACCOUNT como defensa en profundidad frente a sus 10 permisos MCP de Backend', () => {
    const auth = useAuthStore();
    auth.setAuth(makeUser('SERVICE_ACCOUNT'));
    const roleEntry = new Map(Object.entries(ROLE_POLICY_MATRIX.SERVICE_ACCOUNT));
    const backendSvcRow = BACKEND_POLICY_SNAPSHOT.SERVICE_ACCOUNT;

    expect(backendSvcRow.filter((lvl) => lvl === A)).toHaveLength(7);
    expect(backendSvcRow.filter((lvl) => lvl === R)).toHaveLength(3);
    expect(backendSvcRow.filter((lvl) => lvl === D)).toHaveLength(20);

    for (const action of CANONICAL_POLICY_ACTIONS) {
      expect(roleEntry.get(action)).toBe(D);
      expect(auth.canUseUserFeature(action, false)).toBe(false);
      expect(auth.canUseUserFeature(action, true)).toBe(false);
    }
  });

  it('valida paridad en vivo contra fastapi/src/rbac/policy_matrix.py y models/core.py cuando el monorepo completo está montado', () => {
    const backendPolicyPath = path.resolve(__dirname, '../../../fastapi/src/rbac/policy_matrix.py');
    const backendCorePath = path.resolve(__dirname, '../../../fastapi/src/models/core.py');
    if (!fs.existsSync(backendPolicyPath) || !fs.existsSync(backendCorePath)) {
      // En Docker make test-frontend se monta solo vue3:/app; el snapshot arriba cubre la paridad.
      expect(CANONICAL_SYSTEM_ROLES).toHaveLength(11);
      return;
    }

    const coreSource = fs.readFileSync(backendCorePath, 'utf-8');
    const policySource = fs.readFileSync(backendPolicyPath, 'utf-8');
    const liveRoles = parseBackendCoreRoles(coreSource);
    const liveMatrix = parseBackendMatrixRows(policySource);
    const snapshotEntries = new Map(Object.entries(BACKEND_POLICY_SNAPSHOT));

    expect(liveRoles).toEqual([...EXPECTED_CANONICAL_ROLES]);
    expect([...liveMatrix.keys()]).toEqual([...EXPECTED_CANONICAL_ROLES]);

    for (const role of EXPECTED_CANONICAL_ROLES) {
      const liveRow = liveMatrix.get(role);
      const snapshotRow = snapshotEntries.get(role);
      expect(liveRow).toBeDefined();
      expect(snapshotRow).toBeDefined();
      expect([...liveRow!.keys()]).toEqual([...EXPECTED_CANONICAL_ACTIONS]);
      EXPECTED_CANONICAL_ACTIONS.forEach((action, idx) => {
        expect(liveRow!.get(action)).toBe(snapshotRow!.at(idx));
      });
    }
  });
});
