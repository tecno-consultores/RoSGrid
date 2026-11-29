// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

/* eslint-disable sonarjs/no-duplicate-string */
import type { SystemRole, TenantFeatureFlags } from '@/types';

export interface RbacActionRule {
  action: string;
  requireWrite?: boolean;
}

export interface RbacAccessPolicy {
  allowedRoles?: readonly SystemRole[];
  requiredFeature?: keyof TenantFeatureFlags;
  requiredAction?: string;
  requiredWrite?: boolean;
  requiredAnyActions?: readonly string[];
  requiredAnyActionRules?: readonly RbacActionRule[];
  actionBypassRoles?: readonly SystemRole[];
}

export interface RbacAuthEvaluator {
  user: unknown;
  currentRole: SystemRole | null;
  isFeatureEnabled: (flagName: keyof TenantFeatureFlags | string) => boolean;
  canUseUserFeature: (actionCode: string, requireWrite?: boolean) => boolean;
}

const ACTION_L1_OPS = 'L1_OPERATIONS';
const ACTION_CONFIG_L1 = 'CONFIG_STANDARD_L1';
const ACTION_CRITICAL_NET = 'CRITICAL_NETWORK_ACTIONS';
const ACTION_REBOOT = 'REBOOT_SHUTDOWN';
const ACTION_APPROVE_MC = 'APPROVE_MAKER_CHECKER';
const ACTION_BACKUP_GIT = 'MANUAL_BACKUP_DIFF_GIT';
const ACTION_TOPOLOGY_SYSLOG = 'TOPOLOGY_L2_CVE_SYSLOG_MCP';
const ACTION_AUDIT_LOGS = 'AUDIT_LOGS_QUERY';
const ACTION_SUBSCRIBERS = 'SUBSCRIBERS_QOS_PROVISIONING';
const ACTION_FIELD_OPS = 'FIELD_OPS_OPTICAL_NAP_MGMT';
const ACTION_IPAM = 'IPAM_VRFS_PREFIXES_MGMT';
const ACTION_CIS = 'ENTERPRISE_CIS_DRIFT_COMPLIANCE';
const ACTION_SDWAN = 'ENTERPRISE_SDWAN_SLA_ROGUEDHCP';
const ACTION_WIFI = 'WIFI_CAPSMAN_PROVISIONING';

const ALL_HUMAN_ROLES: readonly SystemRole[] = [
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
];

const NON_NOC_ROLES: readonly SystemRole[] = [
  'SUPERADMIN_GLOBAL',
  'TENANT_ADMIN',
  'SUPERVISOR',
  'SUPPORT_L3',
  'SUPPORT_L2',
  'SUPPORT_L1',
  'FIELD_TECH',
  'INVENTORY_MANAGER',
  'AUDITOR',
];

const AUDIT_ADMIN_ROLES: readonly SystemRole[] = [
  'SUPERADMIN_GLOBAL',
  'TENANT_ADMIN',
  'SUPERVISOR',
  'AUDITOR',
];

const BACKUP_ALLOWED_ROLES: readonly SystemRole[] = [
  'SUPERADMIN_GLOBAL',
  'TENANT_ADMIN',
  'SUPERVISOR',
  'SUPPORT_L3',
  'SUPPORT_L2',
  'INVENTORY_MANAGER',
  'AUDITOR',
];

const ADMIN_TENANT_ROLES: readonly SystemRole[] = ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN'];
const AUDITOR_BYPASS_ROLES: readonly SystemRole[] = ['AUDITOR'];

export const ENTERPRISE_ANY_ACTIONS: readonly string[] = [
  ACTION_CIS,
  ACTION_SDWAN,
  ACTION_TOPOLOGY_SYSLOG,
  ACTION_AUDIT_LOGS,
  ACTION_WIFI,
];

const ROUTE_POLICY_ENTRIES: ReadonlyArray<readonly [string, RbacAccessPolicy]> = [
  ['DashboardRoot', { allowedRoles: NON_NOC_ROLES }],
  ['RouterInventory', { allowedRoles: NON_NOC_ROLES }],
  ['NocWallboard', { allowedRoles: ALL_HUMAN_ROLES }],
  [
    'FleetCveMatrix',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredFeature: 'cve_scanner_enabled',
      requiredAction: ACTION_TOPOLOGY_SYSLOG,
    },
  ],
  [
    'MaintenanceWindows',
    {
      allowedRoles: NON_NOC_ROLES,
    },
  ],
  ['TenantsManagement', { allowedRoles: ADMIN_TENANT_ROLES }],
  ['TenantModulesStudio', { allowedRoles: ADMIN_TENANT_ROLES }],
  [
    'UsersAndPermissions',
    {
      allowedRoles: AUDIT_ADMIN_ROLES,
      requiredAction: 'USER_MANAGEMENT',
    },
  ],
  [
    'ActiveSessionsKillSwitch',
    {
      allowedRoles: AUDIT_ADMIN_ROLES,
      requiredAction: 'VIEW_ACTIVE_SESSIONS_KILLSWITCH',
    },
  ],
  [
    'ApprovalsInbox',
    {
      requiredFeature: 'enforce_maker_checker',
      requiredAnyActionRules: [
        { action: ACTION_APPROVE_MC, requireWrite: false },
        { action: ACTION_CONFIG_L1, requireWrite: true },
        { action: ACTION_REBOOT, requireWrite: true },
      ],
      actionBypassRoles: AUDITOR_BYPASS_ROLES,
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'AUDITOR',
      ],
    },
  ],
  [
    'RscGitDiff',
    {
      requiredFeature: 'nightly_backups_enabled',
      requiredAction: ACTION_BACKUP_GIT,
      allowedRoles: BACKUP_ALLOWED_ROLES,
    },
  ],
  [
    'BulkOperations',
    {
      requiredAction: 'BULK_ACTIONS_UPGRADE_ROS',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'SUPPORT_L3', 'SUPPORT_L2'],
    },
  ],
  [
    'ImmutableAuditLogs',
    {
      allowedRoles: AUDIT_ADMIN_ROLES,
      requiredAction: ACTION_AUDIT_LOGS,
    },
  ],
  [
    'IpamManagement',
    {
      requiredAction: ACTION_IPAM,
      allowedRoles: NON_NOC_ROLES,
    },
  ],
  [
    'FieldTechOperations',
    {
      requiredFeature: 'isp_module_enabled',
      requiredAction: ACTION_FIELD_OPS,
      allowedRoles: NON_NOC_ROLES,
    },
  ],
  [
    'SubscribersMap',
    {
      requiredFeature: 'isp_module_enabled',
      requiredAction: ACTION_SUBSCRIBERS,
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'AUDITOR',
      ],
    },
  ],
  [
    'EnterpriseCompliance',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAnyActions: ENTERPRISE_ANY_ACTIONS,
    },
  ],
  [
    'L2Topology',
    {
      requiredFeature: 'l2_topology_enabled',
      requiredAction: ACTION_TOPOLOGY_SYSLOG,
      allowedRoles: ALL_HUMAN_ROLES,
    },
  ],
  [
    'RouterWebFig',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAnyActions: [
        ACTION_L1_OPS,
        'VIEW_OSM_MAP_NOC_CHARTS',
        'WEBFIG_L2_UNIVERSAL',
        ACTION_BACKUP_GIT,
        ACTION_TOPOLOGY_SYSLOG,
      ],
    },
  ],
  [
    'RouterLiveDashboard',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAnyActions: [ACTION_L1_OPS, 'VIEW_OSM_MAP_NOC_CHARTS'],
    },
  ],
  [
    'InterfacesAndSfp',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_L1_OPS,
    },
  ],
  [
    'BridgeSwitching',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAnyActions: [ACTION_L1_OPS, ACTION_CONFIG_L1],
    },
  ],
  [
    'WireGuardVpn',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_CONFIG_L1,
    },
  ],
  [
    'IpAddressesAndDhcp',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_CONFIG_L1,
    },
  ],
  [
    'Ipv6DualStack',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_CONFIG_L1,
    },
  ],
  [
    'FirewallRules',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_CRITICAL_NET,
    },
  ],
  [
    'RoutingBgpOspf',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAnyActions: [ACTION_CRITICAL_NET, ACTION_CONFIG_L1],
    },
  ],
  [
    'PppAndQueues',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: ACTION_CONFIG_L1,
    },
  ],
  [
    'LiveToolsDiagnostics',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: 'LIVE_DIAGNOSTICS',
    },
  ],
  [
    'DynamicLayer2Resource',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredAction: 'WEBFIG_L2_UNIVERSAL',
    },
  ],
  [
    'RouterBackupsGitDiff',
    {
      requiredFeature: 'nightly_backups_enabled',
      requiredAction: ACTION_BACKUP_GIT,
      allowedRoles: BACKUP_ALLOWED_ROLES,
    },
  ],
  [
    'RouterSyslogLive',
    {
      allowedRoles: NON_NOC_ROLES,
      requiredFeature: 'syslog_collector_enabled',
      requiredAction: ACTION_TOPOLOGY_SYSLOG,
    },
  ],
];

export const ROUTE_RBAC_POLICIES = new Map<string, RbacAccessPolicy>(ROUTE_POLICY_ENTRIES);

export function getRoutePolicy(routeName: string): RbacAccessPolicy | undefined {
  return ROUTE_RBAC_POLICIES.get(routeName);
}

function checkActionPolicy(
  policy: RbacAccessPolicy,
  role: SystemRole | null,
  authStore: RbacAuthEvaluator,
): boolean {
  if (role && policy.actionBypassRoles?.includes(role)) {
    return true;
  }
  if (
    policy.requiredAction &&
    !authStore.canUseUserFeature(policy.requiredAction, policy.requiredWrite)
  ) {
    return false;
  }
  if (
    policy.requiredAnyActions &&
    !policy.requiredAnyActions.some((action) => authStore.canUseUserFeature(action, false))
  ) {
    return false;
  }
  return (
    !policy.requiredAnyActionRules ||
    policy.requiredAnyActionRules.some((rule) =>
      authStore.canUseUserFeature(rule.action, Boolean(rule.requireWrite)),
    )
  );
}

export function evaluatePolicyAccess(
  policy: RbacAccessPolicy | undefined,
  authStore: RbacAuthEvaluator,
  allowUnauthenticatedFallback = false,
): boolean {
  if (!authStore.user && allowUnauthenticatedFallback) {
    if (policy?.requiredFeature) {
      return authStore.isFeatureEnabled(policy.requiredFeature);
    }
    return true;
  }
  const role = authStore.currentRole;
  if (!role || role === 'SERVICE_ACCOUNT') {
    return false;
  }
  if (!policy) {
    return true;
  }
  if (policy.allowedRoles && !policy.allowedRoles.includes(role)) {
    return false;
  }
  if (policy.requiredFeature && !authStore.isFeatureEnabled(policy.requiredFeature)) {
    return false;
  }
  return checkActionPolicy(policy, role, authStore);
}

export function canAccessRouteName(
  routeName: string,
  authStore: RbacAuthEvaluator,
  allowUnauthenticatedFallback = false,
): boolean {
  return evaluatePolicyAccess(getRoutePolicy(routeName), authStore, allowUnauthenticatedFallback);
}

export function canWriteWebFig(
  actionCode: string,
  authStore: RbacAuthEvaluator,
  allowUnauthenticatedFallback = true,
): boolean {
  if (!authStore.user) {
    return allowUnauthenticatedFallback;
  }
  if (authStore.currentRole === 'AUDITOR' || authStore.currentRole === 'SERVICE_ACCOUNT') {
    return false;
  }
  return authStore.canUseUserFeature(actionCode, true);
}

export function canCancelMaintenanceWindow(
  authStore: RbacAuthEvaluator,
  allowUnauthenticatedFallback = true,
): boolean {
  if (!authStore.user) {
    return allowUnauthenticatedFallback;
  }
  const role = authStore.currentRole;
  const allowedCancelRoles: readonly SystemRole[] = [
    'SUPERADMIN_GLOBAL',
    'TENANT_ADMIN',
    'SUPERVISOR',
    'SUPPORT_L3',
  ];
  return (
    Boolean(role && allowedCancelRoles.includes(role)) &&
    authStore.canUseUserFeature('SCHEDULE_MAINTENANCE', true)
  );
}
