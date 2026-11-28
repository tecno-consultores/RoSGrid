# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Servicios modulares de Cumplimiento Corporativo: Golden Baselines, Drift Revert y CIS Benchmark."""

from src.services.compliance.baselines import (
    DEFAULT_BASELINE_TEMPLATES,
    compute_config_drift_diff,
    normalize_rsc_content,
)
from src.services.compliance.cis_catalog import (
    CIS_CATALOG_BASE,
    CIS_DIRECTIVES_DEF,
    build_default_cis_rules,
    get_tenant_cis_policies,
)
from src.services.compliance.cis_evaluator import (
    CIS_DIRECTIVE_EVALUATORS,
    compute_cis_score_and_grade,
    evaluate_cis_rules,
)
from src.services.compliance.cis_hardening import (
    CIS_REMEDIATION_HANDLERS,
    CisHardenSecrets,
    CisPreconditionError,
    apply_cis_hardening_directives,
    resolve_harden_secrets,
)
from src.services.compliance.cis_probes import (
    CisRouterTelemetryState,
    collect_cis_router_state,
)
from src.services.compliance.drift_revert import (
    apply_bridge_set,
    apply_collection_add,
    apply_ip_service_set,
    apply_revert_baseline,
    compute_revert_status,
    execute_baseline_directive,
    join_rsc_continuations,
    parse_baseline_commands,
    parse_cli_directive,
    resolve_revert_telemetry,
    split_cli_args,
    strip_cli_selectors,
    strip_cli_selectors_raw,
)

__all__ = [
    "CIS_CATALOG_BASE",
    "CIS_DIRECTIVES_DEF",
    "CIS_DIRECTIVE_EVALUATORS",
    "CIS_REMEDIATION_HANDLERS",
    "CisHardenSecrets",
    "CisPreconditionError",
    "CisRouterTelemetryState",
    "DEFAULT_BASELINE_TEMPLATES",
    "apply_bridge_set",
    "apply_cis_hardening_directives",
    "apply_collection_add",
    "apply_ip_service_set",
    "apply_revert_baseline",
    "build_default_cis_rules",
    "collect_cis_router_state",
    "compute_cis_score_and_grade",
    "compute_config_drift_diff",
    "compute_revert_status",
    "evaluate_cis_rules",
    "execute_baseline_directive",
    "get_tenant_cis_policies",
    "join_rsc_continuations",
    "normalize_rsc_content",
    "parse_baseline_commands",
    "parse_cli_directive",
    "resolve_harden_secrets",
    "resolve_revert_telemetry",
    "split_cli_args",
    "strip_cli_selectors",
    "strip_cli_selectors_raw",
]
