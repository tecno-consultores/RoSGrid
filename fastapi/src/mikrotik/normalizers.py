# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Normalizadores deterministas de tipos de RouterOS v7+ para Python y Pydantic."""

import re
from typing import Any

_DURATION_REGEX = re.compile(
    r"((?P<weeks>\d+)w)?((?P<days>\d+)d)?((?P<hours>\d+)h)?((?P<minutes>\d+)m)?((?P<seconds>\d+)s)?"
)
_ROS7_PING_TIME_RE = re.compile(r"^(?:(?P<s>\d+(?:\.\d+)?)s)?(?:(?P<ms>\d+(?:\.\d+)?)ms)?(?:(?P<us>\d+(?:\.\d+)?)us)?$")
_BYTES_MULTIPLIERS = {
    "k": 1024,
    "m": 1024**2,
    "g": 1024**3,
    "t": 1024**4,
}


def normalize_routeros_bool(val: Any) -> bool:
    """Convierte cualquier representación booleana de RouterOS en bool nativo de Python."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        cleaned = val.strip().lower()
        return cleaned in {"true", "yes", "1", "on", "enabled"}
    return False


def to_routeros_bool(val: bool) -> str:
    """Convierte un bool de Python a la cadena 'true' o 'false' esperada por RouterOS v7."""
    return "true" if val else "false"


def _parse_time_colon_format(val: str) -> int:
    try:
        parts = val.split(":")
        if len(parts) == 3:
            h, m, s = map(int, parts)
            return h * 3600 + m * 60 + s
        if len(parts) == 2:
            m, s = map(int, parts)
            return m * 60 + s
        return int(parts[0])
    except (TypeError, ValueError):
        return 0


def _parse_time_unit_format(val: str) -> int:
    compact = val.replace(" ", "")
    match = _DURATION_REGEX.fullmatch(compact)
    if not match:
        return 0
    w = int(match.group("weeks") or 0)
    d = int(match.group("days") or 0)
    h = int(match.group("hours") or 0)
    m = int(match.group("minutes") or 0)
    s = int(match.group("seconds") or 0)
    return w * 604800 + d * 86400 + h * 3600 + m * 60 + s


def parse_routeros_duration(val: str | float | None) -> int:
    """Parsea representaciones de tiempo de RouterOS (ej. '00:01:00', '1d 00:01:00', '1h30m', '10s') a segundos."""
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    cleaned = str(val).strip().lower()
    if not cleaned:
        return 0
    if ":" in cleaned:
        prefix_match = re.match(r"^((?:\d+\s*[wd]\s*)+)(.+)$", cleaned)
        if prefix_match:
            return _parse_time_unit_format(prefix_match.group(1)) + _parse_time_colon_format(
                prefix_match.group(2).strip()
            )
        return _parse_time_colon_format(cleaned)
    if cleaned.isdigit():
        return int(cleaned)
    return _parse_time_unit_format(cleaned)


def format_routeros_duration(seconds: int) -> str:
    """Formatea segundos en formato 'HH:MM:SS' de RouterOS."""
    total = max(0, seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_routeros_bytes(val: str | float | None) -> int:
    """Parsea tamaños y capacidades con sufijos ('100M', '1G', '512k') a bytes enteros."""
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    cleaned = str(val).strip().lower()
    if not cleaned:
        return 0
    if cleaned.isdigit():
        return int(cleaned)

    unit = cleaned[-1]
    multiplier = _BYTES_MULTIPLIERS.get(unit)
    if multiplier is not None:
        num_part = cleaned[:-1].strip()
        try:
            return int(float(num_part) * multiplier)
        except ValueError:
            return 0
    return 0


def clean_rsc_export_comments(
    content: str,
    *,
    strip_all_comments: bool = False,
    trailing_newline: bool = True,
) -> str:
    """Elimina comentarios dinámicos de scripts .rsc para diffs deterministas y descarta salidas vacías."""
    cleaned_lines: list[str] = []
    for line in content.splitlines():
        trimmed = line.strip()
        if strip_all_comments:
            if trimmed.startswith("#"):
                continue
        elif trimmed.startswith("#") and "by routeros" in trimmed.lower():
            continue
        cleaned_lines.append(line)
    cleaned = "\n".join(cleaned_lines).strip()
    if not cleaned or cleaned in ("[]", "{}"):
        return ""
    return f"{cleaned}\n" if trailing_newline else cleaned


def _parse_matched_ping_groups(match: re.Match[str]) -> float:
    sec = float(match.group("s") or 0.0)
    ms = float(match.group("ms") or 0.0)
    us = float(match.group("us") or 0.0)
    return round((sec * 1000.0) + ms + (us / 1000.0), 2)


def parse_ros7_ping_time_ms(raw_time: Any) -> float | None:
    """Convierte tiempos RTT de RouterOS v7 ('4ms520us', '650us', '12ms', '1s20ms') a ms."""
    if isinstance(raw_time, (int, float)):
        return float(raw_time)
    text = "" if raw_time is None else str(raw_time).strip().lower()
    if not text:
        return None
    match = _ROS7_PING_TIME_RE.match(text)
    if match and any(match.group(g) for g in ("s", "ms", "us")):
        return _parse_matched_ping_groups(match)
    try:
        return round(float(text.replace("ms", "").strip()), 2)
    except ValueError:
        return None


def _row_has_summary_loss(row: dict[str, Any]) -> float | None:
    if "packet-loss" not in row:
        return None
    try:
        return max(0.0, min(100.0, float(str(row["packet-loss"]).rstrip("%").strip())))
    except ValueError:
        return None


def _extract_row_rtt(row: dict[str, Any]) -> float | None:
    if str(row.get("status", "")).strip().lower() == "timeout":
        return None
    if str(row.get("packet-loss", "")).strip().rstrip("%") == "100":
        return None
    return parse_ros7_ping_time_ms(row.get("avg-rtt") or row.get("time") or row.get("rtt"))


def extract_ping_rtts_and_loss(ping_res: Any, expected_count: int = 3) -> tuple[list[float], float]:
    """Extrae lista de RTT válidos en ms y porcentaje real de pérdida desde /rest/ping."""
    rows = [row for row in ping_res if isinstance(row, dict)] if isinstance(ping_res, list) else []
    if not rows:
        return [], 100.0
    rtts = [rtt for row in rows if (rtt := _extract_row_rtt(row)) is not None]
    if not rtts:
        return [], 100.0
    summary_losses = [loss for row in rows if (loss := _row_has_summary_loss(row)) is not None]
    if summary_losses:
        return rtts, round(summary_losses[-1], 2)
    total = max(1, expected_count, len(rows))
    loss_pct = max(0.0, min(100.0, ((total - len(rtts)) / total) * 100.0))
    return rtts, round(loss_pct, 2)
