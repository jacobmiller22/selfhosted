"""Shared helpers, Grafana 11.2 primitives, template variables, and canonical SQLite CTEs."""

from __future__ import annotations

from typing import Any

DS = {
    "type": "frser-sqlite-datasource",
    "uid": "actual-sqlite",
}

FIN_INTEL_TAGS = ["fin-intel", "actual", "sqlite", "finance"]

SHARED_NAV_LINKS = [
    {
        "asDropdown": False,
        "icon": "dashboard",
        "includeVars": False,
        "keepTime": False,
        "tags": ["fin-intel"],
        "targetBlank": False,
        "title": "Financial Intelligence",
        "tooltip": "Navigate across all 7 Financial Intelligence dashboards",
        "type": "dashboards",
    }
]

SPLIT_TX_GUARD = "COALESCE(t.tombstone, 0) = 0 AND (t.isParent IS NULL OR t.isParent = 0)"
NON_TRANSFER_GUARD = "t.transferred_id IS NULL AND (p.transfer_acct IS NULL OR p.transfer_acct = '')"

# Attribute migrated joint "Income" category paychecks to the receiving account's owner ([J]/[P])
EFFECTIVE_INCOME_OWNER_EXPR = (
    "LOWER(CASE WHEN LOWER(COALESCE(mc.owner, 'joint')) = 'joint' "
    "THEN COALESCE(ma.owner, 'joint') ELSE mc.owner END)"
)

ANCHOR_CTE = """anchor AS (
  SELECT
    MIN(
      COALESCE(MAX(date), CAST(strftime('%Y%m%d', 'now') AS INTEGER)),
      CAST(strftime('%Y%m%d', 'now') AS INTEGER)
    ) AS max_d
  FROM transactions
  WHERE COALESCE(tombstone, 0) = 0
),
anchor_dt AS (
  SELECT
    max_d,
    substr(CAST(max_d AS TEXT), 1, 4) || '-' || substr(CAST(max_d AS TEXT), 5, 2) || '-' || substr(CAST(max_d AS TEXT), 7, 2) AS max_iso,
    CAST(substr(CAST(max_d AS TEXT), 1, 6) AS INTEGER) AS max_month
  FROM anchor
)"""


def owner_filter(col: str = "owner") -> str:
    return f"(LOWER('$owner') = 'all' OR LOWER(COALESCE({col}, 'joint')) = LOWER('$owner'))"


def sql_target(ref_id: str, sql: str, time_columns: list[str] | None = None) -> dict[str, Any]:
    cleaned = sql.strip()
    target: dict[str, Any] = {
        "datasource": DS,
        "format": "table",
        "queryType": "table",
        "rawSql": cleaned,
        "rawQueryText": cleaned,
        "queryText": cleaned,
        "refId": ref_id,
    }
    if time_columns:
        target["timeColumns"] = time_columns
    return target


def var_custom(
    name: str,
    label: str,
    options: list[tuple[str, str]],
    default_value: str,
) -> dict[str, Any]:
    """Build a Grafana custom template variable supporting clean Label:value pairs."""
    query_parts = []
    opt_objs = []
    default_text = default_value
    for text, value in options:
        if text == value:
            query_parts.append(value)
        else:
            query_parts.append(f"{text} : {value}")
        selected = value == default_value
        if selected:
            default_text = text
        opt_objs.append({"selected": selected, "text": text, "value": value})

    return {
        "current": {"selected": True, "text": default_text, "value": default_value},
        "hide": 0,
        "includeAll": False,
        "label": label,
        "multi": False,
        "name": name,
        "options": opt_objs,
        "query": ", ".join(query_parts),
        "skipUrlSync": False,
        "type": "custom",
    }


def var_owner() -> dict[str, Any]:
    return var_custom(
        name="owner",
        label="Owner",
        options=[("All", "all"), ("J", "j"), ("P", "p"), ("Joint", "joint")],
        default_value="all",
    )


def var_tax_haircut(default: str = "20") -> dict[str, Any]:
    return var_custom(
        name="tax_haircut_pct",
        label="Est. Future Tax on 401(k) %",
        options=[("0%", "0"), ("15%", "15"), ("20%", "20"), ("25%", "25"), ("30%", "30")],
        default_value=default,
    )


def var_query_single(
    name: str,
    label: str,
    sql: str,
    all_value: str = "__ALL__",
) -> dict[str, Any]:
    cleaned = sql.strip()
    return {
        "allValue": all_value,
        "current": {"selected": True, "text": "All", "value": "$__all"},
        "datasource": DS,
        "definition": cleaned,
        "hide": 0,
        "includeAll": True,
        "label": label,
        "multi": False,
        "name": name,
        "query": cleaned,
        "refresh": 1,
        "regex": "",
        "skipUrlSync": False,
        "sort": 1,
        "type": "query",
    }


def stat_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    unit: str = "currencyUSD",
    thresholds: list[dict[str, Any]] | None = None,
    color_mode: str = "thresholds",
    graph_mode: str = "none",
) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "unit": unit,
        "color": {"mode": color_mode},
    }
    if thresholds is not None:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "stat",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql)],
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "colorMode": "value",
            "graphMode": graph_mode,
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto",
        },
    }


def gauge_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    unit: str = "suffix: mo",
    min_val: float = 0,
    max_val: float = 18,
    thresholds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    steps = thresholds or [
        {"color": "red", "value": None},
        {"color": "yellow", "value": 3.0},
        {"color": "green", "value": 6.0},
    ]
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "gauge",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql)],
        "fieldConfig": {
            "defaults": {
                "min": min_val,
                "max": max_val,
                "unit": unit,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
            },
            "overrides": [],
        },
        "options": {
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": True,
            "showThresholdMarkers": True,
        },
    }


def table_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "table",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql)],
        "fieldConfig": {
            "defaults": {"custom": {"align": "auto"}},
            "overrides": overrides or [],
        },
        "options": {"showHeader": True},
    }


def pie_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    unit: str = "currencyUSD",
) -> dict[str, Any]:
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "piechart",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql)],
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "options": {
            "displayLabels": ["percent"],
            "legend": {
                "displayMode": "table",
                "placement": "right",
                "showLegend": True,
                "values": ["value", "percent"],
            },
            "pieType": "donut",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": True},
        },
    }


def bargauge_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    unit: str = "none",
    min_val: float = 0,
    max_val: float = 100,
    thresholds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    steps = thresholds or [
        {"color": "green", "value": None},
        {"color": "yellow", "value": 50},
        {"color": "red", "value": 85},
    ]
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "bargauge",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql)],
        "fieldConfig": {
            "defaults": {
                "min": min_val,
                "max": max_val,
                "unit": unit,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
            },
            "overrides": [],
        },
        "options": {
            "displayMode": "gradient",
            "orientation": "horizontal",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": True},
            "showUnfilled": True,
        },
    }


def timeseries_panel(
    panel_id: int,
    title: str,
    description: str,
    sql: str,
    grid_pos: dict[str, int],
    unit: str = "currencyUSD",
    overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "timeseries",
        "gridPos": grid_pos,
        "datasource": DS,
        "targets": [sql_target("A", sql, time_columns=["time"])],
        "fieldConfig": {
            "defaults": {
                "custom": {
                    "drawStyle": "line",
                    "lineInterpolation": "smooth",
                    "lineWidth": 2,
                    "pointSize": 4,
                    "showPoints": "auto",
                },
                "unit": unit,
            },
            "overrides": overrides or [],
        },
        "options": {
            "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull"]},
            "tooltip": {"mode": "multi"},
        },
    }


def unit_override(col_name: str, unit: str, align: str | None = None) -> dict[str, Any]:
    props: list[dict[str, Any]] = [{"id": "unit", "value": unit}]
    if align:
        props.append({"id": "custom.align", "value": align})
    return {"matcher": {"id": "byName", "options": col_name}, "properties": props}


def text_guide_panel(
    panel_id: int,
    title: str,
    description: str,
    content: str,
    h: int = 3,
    y: int = 0,
) -> dict[str, Any]:
    return {
        "id": panel_id,
        "title": title,
        "description": description,
        "type": "text",
        "gridPos": {"h": h, "w": 24, "x": 0, "y": y},
        "options": {
            "code": {"language": "markdown", "showLineNumbers": False, "showMiniMap": False},
            "content": content.strip(),
            "mode": "markdown",
        },
    }


def make_dashboard(
    uid: str,
    title: str,
    description: str,
    panels: list[dict[str, Any]],
    variables: list[dict[str, Any]],
    extra_tags: list[str] | None = None,
) -> dict[str, Any]:
    tags = list(dict.fromkeys(FIN_INTEL_TAGS + (extra_tags or [])))
    return {
        "annotations": {
            "list": [
                {
                    "builtIn": 1,
                    "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                    "enable": True,
                    "hide": True,
                    "name": "Annotations & Alerts",
                    "type": "dashboard",
                }
            ]
        },
        "description": description,
        "editable": True,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": SHARED_NAV_LINKS,
        "liveNow": False,
        "panels": panels,
        "refresh": "",
        "schemaVersion": 39,
        "tags": tags,
        "templating": {"list": variables},
        "time": {"from": "now-90d", "to": "now"},
        "timepicker": {"refresh_intervals": ["30m", "1h", "2h", "1d"]},
        "timezone": "browser",
        "title": title,
        "uid": uid,
        "version": 1,
    }
