#!/usr/bin/env python3
"""
Unit tests validating Grafana service configuration, provisioning files,
and declarative dashboard JSON schemas for host and container telemetry.
"""

import json
import subprocess
import unittest
from pathlib import Path
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_ROOT / "monitoring" / "compose.yml"
DATASOURCES_DIR = REPO_ROOT / "monitoring" / "grafana" / "provisioning" / "datasources"
DASHBOARDS_DIR = REPO_ROOT / "monitoring" / "grafana" / "provisioning" / "dashboards"
DASHBOARDS_JSON_DIR = REPO_ROOT / "monitoring" / "grafana" / "dashboards"


class TestGrafanaCompose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assertTrue(COMPOSE_FILE.exists(), f"{COMPOSE_FILE} does not exist")
        with open(COMPOSE_FILE, "r", encoding="utf-8") as f:
            cls.compose_text = f.read()
        cls.compose_data = yaml.safe_load(cls.compose_text)

    def test_compose_file_exists_and_parses(self):
        self.assertIsInstance(self.compose_data, dict, "Compose file must parse as a dictionary")
        self.assertIn("services", self.compose_data)
        self.assertIn("networks", self.compose_data)
        self.assertIn("volumes", self.compose_data)

    def test_grafana_service_definition(self):
        services = self.compose_data.get("services", {})
        self.assertIn("grafana", services, "'grafana' service must be defined in compose.yml")
        grafana = services["grafana"]

        # Image & Identity
        self.assertEqual(grafana.get("image"), "grafana/grafana:11.2.0")
        self.assertEqual(grafana.get("container_name"), "grafana")
        self.assertEqual(grafana.get("restart"), "unless-stopped")

    def test_grafana_resource_limits(self):
        services = self.compose_data.get("services", {})
        grafana = services.get("grafana", {})

        # Strict resource bounds
        self.assertEqual(grafana.get("mem_limit"), "256m")
        self.assertEqual(float(grafana.get("cpus")), 0.25)

        deploy_res = grafana.get("deploy", {}).get("resources", {})
        limits = deploy_res.get("limits", {})
        self.assertEqual(limits.get("memory"), "256M")
        self.assertEqual(float(limits.get("cpus")), 0.25)

        reservations = deploy_res.get("reservations", {})
        self.assertEqual(reservations.get("memory"), "128M")

    def test_grafana_environment_variables(self):
        services = self.compose_data.get("services", {})
        grafana = services.get("grafana", {})
        env = grafana.get("environment", [])

        # Normalize env list or dict
        if isinstance(env, list):
            env_map = {}
            for item in env:
                k, v = item.split("=", 1)
                env_map[k] = v
        else:
            env_map = env

        self.assertIn("GF_SECURITY_ADMIN_USER", env_map)
        self.assertIn("GF_SECURITY_ADMIN_PASSWORD", env_map)
        self.assertEqual(env_map.get("GF_USERS_ALLOW_SIGN_UP"), "false")
        self.assertIn("GF_SERVER_ROOT_URL", env_map)
        self.assertIn("https://monitoring.cloud.jacobmiller22.com", env_map["GF_SERVER_ROOT_URL"])
        self.assertEqual(env_map.get("GF_SERVER_SERVE_FROM_SUB_PATH"), "false")
        self.assertEqual(env_map.get("GF_ANALYTICS_REPORTING_ENABLED"), "false")
        self.assertEqual(env_map.get("GF_ANALYTICS_CHECK_FOR_UPDATES"), "false")
        self.assertEqual(env_map.get("GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES"), "false")
        self.assertEqual(env_map.get("GF_INSTALL_PLUGINS"), "frser-sqlite-datasource")
        self.assertEqual(env_map.get("GF_SERVER_ENABLE_GZIP"), "true")

    def test_grafana_volume_mounts_and_declarations(self):
        services = self.compose_data.get("services", {})
        grafana = services.get("grafana", {})
        volumes = grafana.get("volumes", [])

        # Required volume mounts
        self.assertTrue(
            any("grafana-data:/var/lib/grafana" in str(v) for v in volumes),
            f"grafana must mount grafana-data:/var/lib/grafana, found: {volumes}"
        )
        self.assertTrue(
            any("./grafana/provisioning/datasources:/etc/grafana/provisioning/datasources:ro" in str(v) for v in volumes),
            f"grafana must mount datasources provisioning read-only, found: {volumes}"
        )
        self.assertTrue(
            any("./grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro" in str(v) for v in volumes),
            f"grafana must mount dashboards provisioning read-only, found: {volumes}"
        )
        self.assertTrue(
            any("./grafana/dashboards:/var/lib/grafana/dashboards:ro" in str(v) for v in volumes),
            f"grafana must mount dashboards folder read-only, found: {volumes}"
        )
        self.assertTrue(
            any("actual-analytics-data:/var/lib/grafana/data/actual:ro" in str(v) for v in volumes),
            f"grafana must mount actual-analytics-data read-only, found: {volumes}"
        )
        self.assertTrue(
            any("btcupdown-data:/var/lib/grafana/data/btcupdown:ro" in str(v) for v in volumes),
            f"grafana must mount btcupdown-data read-only, found: {volumes}"
        )

        # Top-level volume declaration
        top_volumes = self.compose_data.get("volumes", {})
        self.assertIn("grafana-data", top_volumes)
        self.assertIn("actual-analytics-data", top_volumes)
        self.assertIn("btcupdown-data", top_volumes)

    def test_grafana_networks(self):
        services = self.compose_data.get("services", {})
        grafana = services.get("grafana", {})
        networks = grafana.get("networks", [])
        self.assertIn("monitoring", networks, "grafana must join 'monitoring' network")
        self.assertIn("nginx-proxy-manager", networks, "grafana must join 'nginx-proxy-manager' network")

    def test_grafana_healthcheck(self):
        services = self.compose_data.get("services", {})
        grafana = services.get("grafana", {})
        healthcheck = grafana.get("healthcheck", {})
        self.assertIsNotNone(healthcheck)
        test_cmd = healthcheck.get("test", [])
        test_cmd_str = " ".join(test_cmd) if isinstance(test_cmd, list) else str(test_cmd)
        self.assertIn("http://127.0.0.1:3000/api/health", test_cmd_str)

    def test_docker_compose_config_validation(self):
        res = subprocess.run(
            ["docker", "compose", "-f", str(COMPOSE_FILE), "config"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        self.assertEqual(
            res.returncode,
            0,
            f"docker compose config failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )

    def test_actual_analytics_exporter_service_definition(self):
        services = self.compose_data.get("services", {})
        self.assertIn("actual-analytics-exporter", services, "'actual-analytics-exporter' must be defined in monitoring/compose.yml")
        exp = services["actual-analytics-exporter"]
        self.assertEqual(exp.get("container_name"), "actual-analytics-exporter")
        self.assertEqual(exp.get("restart"), "unless-stopped")
        self.assertEqual(exp.get("mem_limit"), "192m")
        self.assertEqual(float(exp.get("cpus")), 0.25)
        volumes = exp.get("volumes", [])
        self.assertTrue(
            any("actual-analytics-data:/app/export" in str(v) for v in volumes),
            f"exporter must mount actual-analytics-data:/app/export, found: {volumes}"
        )
        networks = exp.get("networks", [])
        self.assertIn("monitoring", networks)
        self.assertIn("nginx-proxy-manager", networks)
        hc = exp.get("healthcheck", {})
        self.assertIn("127.0.0.1:3085/health", " ".join(hc.get("test", [])))


class TestGrafanaProvisioning(unittest.TestCase):
    def test_datasource_provisioning_files(self):
        datasources_file = DATASOURCES_DIR / "datasources.yml"
        self.assertTrue(datasources_file.exists(), f"{datasources_file} must exist")

        with open(datasources_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        self.assertIsInstance(data, dict)
        datasources = data.get("datasources", [])
        self.assertTrue(len(datasources) > 0)

        vm_ds = next((ds for ds in datasources if ds.get("name") == "VictoriaMetrics"), None)
        self.assertIsNotNone(vm_ds, f"VictoriaMetrics datasource not found in {datasources_file}")
        self.assertEqual(vm_ds.get("type"), "prometheus")
        self.assertEqual(vm_ds.get("uid"), "victoriametrics")
        self.assertEqual(vm_ds.get("access"), "proxy")
        self.assertEqual(vm_ds.get("url"), "http://victoria-metrics:8428")
        self.assertTrue(vm_ds.get("isDefault"))
        json_data = vm_ds.get("jsonData", {})
        self.assertEqual(json_data.get("httpMethod"), "POST")
        self.assertEqual(json_data.get("timeInterval"), "15s")

    def test_dashboard_provider_configuration(self):
        dashboards_file = DASHBOARDS_DIR / "dashboards.yml"
        self.assertTrue(dashboards_file.exists(), f"{dashboards_file} must exist")
        with open(dashboards_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        providers = data.get("providers", [])
        self.assertTrue(len(providers) > 0)
        provider = providers[0]
        self.assertEqual(provider.get("type"), "file")
        options = provider.get("options", {})
        self.assertEqual(options.get("path"), "/var/lib/grafana/dashboards")
        self.assertTrue(options.get("foldersFromFilesStructure", False))

    def test_actual_sqlite_datasource_provisioning(self):
        sqlite_ds_file = DATASOURCES_DIR / "actual-sqlite.yml"
        self.assertTrue(sqlite_ds_file.exists(), f"{sqlite_ds_file} must exist")
        with open(sqlite_ds_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        self.assertIsInstance(data, dict)
        datasources = data.get("datasources", [])
        self.assertTrue(len(datasources) > 0)
        actual_ds = datasources[0]
        self.assertEqual(actual_ds.get("name"), "Actual Budget SQLite")
        self.assertEqual(actual_ds.get("uid"), "actual-sqlite")
        self.assertEqual(actual_ds.get("type"), "frser-sqlite-datasource")
        self.assertEqual(actual_ds.get("access"), "proxy")
        self.assertFalse(actual_ds.get("isDefault"))
        self.assertEqual(actual_ds.get("jsonData", {}).get("path"), "/var/lib/grafana/data/actual/db.sqlite")

    def test_btcupdown_sqlite_datasource_provisioning(self):
        sqlite_ds_file = DATASOURCES_DIR / "btcupdown-sqlite.yml"
        self.assertTrue(sqlite_ds_file.exists(), f"{sqlite_ds_file} must exist")
        with open(sqlite_ds_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        self.assertIsInstance(data, dict)
        datasources = data.get("datasources", [])
        self.assertTrue(len(datasources) > 0)
        btc_ds = datasources[0]
        self.assertEqual(btc_ds.get("name"), "SQLite (btcupdown)")
        self.assertEqual(btc_ds.get("uid"), "btcupdown-sqlite")
        self.assertEqual(btc_ds.get("type"), "frser-sqlite-datasource")
        self.assertEqual(btc_ds.get("access"), "proxy")
        self.assertFalse(btc_ds.get("isDefault"))
        self.assertEqual(btc_ds.get("jsonData", {}).get("path"), "/var/lib/grafana/data/btcupdown/broker.sqlite")


class TestGrafanaDashboards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host_file = next(DASHBOARDS_JSON_DIR.rglob("host-metrics.json"))
        container_file = next(DASHBOARDS_JSON_DIR.rglob("container-metrics.json"))
        dr_file = next(DASHBOARDS_JSON_DIR.rglob("dr-and-backups.json"))

        cls.assertTrue(host_file.exists(), f"{host_file} must exist")
        cls.assertTrue(container_file.exists(), f"{container_file} must exist")
        cls.assertTrue(dr_file.exists(), f"{dr_file} must exist")

        with open(host_file, "r", encoding="utf-8") as f:
            cls.host_data = json.load(f)
        with open(container_file, "r", encoding="utf-8") as f:
            cls.container_data = json.load(f)
        with open(dr_file, "r", encoding="utf-8") as f:
            cls.dr_data = json.load(f)

    def test_host_metrics_dashboard(self):
        self.assertEqual(self.host_data.get("uid"), "host-overview")
        self.assertEqual(self.host_data.get("title"), "Host Overview & Capacity (bjorn)")

        # Collect all query expressions across panels
        exprs = []
        for panel in self.host_data.get("panels", []):
            for target in panel.get("targets", []):
                if "expr" in target:
                    exprs.append(target["expr"])

        expr_blob = " ".join(exprs)

        # Storage
        self.assertIn('node_filesystem_size_bytes{mountpoint=~"/|/host",fstype!~"tmpfs|ramfs"}', expr_blob)
        self.assertIn('node_filesystem_free_bytes{mountpoint=~"/|/host",fstype!~"tmpfs|ramfs"}', expr_blob)
        self.assertIn('100 - ((node_filesystem_avail_bytes{mountpoint=~"/|/host",fstype!~"tmpfs|ramfs"} * 100) / node_filesystem_size_bytes{mountpoint=~"/|/host",fstype!~"tmpfs|ramfs"})', expr_blob)

        # Memory & Swap
        self.assertIn("node_memory_MemTotal_bytes", expr_blob)
        self.assertIn("node_memory_MemAvailable_bytes", expr_blob)
        self.assertIn("node_memory_SwapTotal_bytes", expr_blob)
        self.assertIn("node_memory_SwapFree_bytes", expr_blob)

        # CPU & Load
        self.assertIn('100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)', expr_blob)
        self.assertIn("node_load1", expr_blob)
        self.assertIn("node_load5", expr_blob)
        self.assertIn("node_load15", expr_blob)

        # Network
        self.assertIn('rate(node_network_receive_bytes_total{device!~"lo|docker.*|veth.*|br-.*"}[5m])', expr_blob)
        self.assertIn('rate(node_network_transmit_bytes_total{device!~"lo|docker.*|veth.*|br-.*"}[5m])', expr_blob)

    def test_container_metrics_dashboard(self):
        self.assertEqual(self.container_data.get("uid"), "container-telemetry")
        self.assertEqual(self.container_data.get("title"), "Container Telemetry & Resource Attribution")

        # Verify templating variable
        variables = self.container_data.get("templating", {}).get("list", [])
        self.assertTrue(len(variables) > 0, "Dashboard must declare template variables")
        var = variables[0]
        self.assertTrue(var.get("includeAll"), "Variable must support 'All' option")
        query = var.get("query", {})
        query_str = query.get("query", "") if isinstance(query, dict) else str(query)
        self.assertIn("label_values(container_cpu_usage_seconds_total, name)", query_str)

        # Collect all query expressions across panels
        exprs = []
        for panel in self.container_data.get("panels", []):
            for target in panel.get("targets", []):
                if "expr" in target:
                    exprs.append(target["expr"])

        expr_blob = " ".join(exprs)

        # Top CPU
        self.assertIn('topk(10, sum(rate(container_cpu_usage_seconds_total{name!="",image!=""}[5m])) by (name) * 100)', expr_blob)

        # Top Memory
        self.assertIn('topk(10, sum(container_memory_working_set_bytes{name!="",image!=""}) by (name))', expr_blob)

        # Network
        self.assertIn('sum(rate(container_network_receive_bytes_total{name!="",image!=""}[5m])) by (name)', expr_blob)
        self.assertIn('sum(rate(container_network_transmit_bytes_total{name!="",image!=""}[5m])) by (name)', expr_blob)

        # Disk I/O
        self.assertIn('sum(rate(container_fs_reads_bytes_total{name!="",image!=""}[5m])) by (name)', expr_blob)
        self.assertIn('sum(rate(container_fs_writes_bytes_total{name!="",image!=""}[5m])) by (name)', expr_blob)

    def test_dr_and_backups_dashboard(self):
        self.assertEqual(self.dr_data.get("uid"), "dr-and-backups")
        self.assertIn("Disaster Recovery", self.dr_data.get("title", ""))

        # Collect query expressions
        exprs = []
        for panel in self.dr_data.get("panels", []):
            for target in panel.get("targets", []):
                if "expr" in target:
                    exprs.append(target["expr"])
        expr_blob = " ".join(exprs)

        # DR & backup metrics
        self.assertIn("selfhosted_backup_last_timestamp_seconds", expr_blob)
        self.assertIn("selfhosted_backup_size_bytes", expr_blob)
        self.assertIn("selfhosted_backup_status", expr_blob)
        self.assertIn("selfhosted_dr_drill_rto_seconds", expr_blob)
        self.assertIn("selfhosted_dr_drill_rpo_seconds", expr_blob)
        self.assertIn("selfhosted_dr_drill_status", expr_blob)

        # Validate ELI5 descriptions on visual panels
        visual_panels = [p for p in self.dr_data.get("panels", []) if p.get("type") not in ("row", "text")]
        for p in visual_panels:
            desc = p.get("description", "")
            self.assertIn("What is RTO?", desc)
            self.assertIn("What is RPO?", desc)
            self.assertIn("What should I do if this is red?", desc)


class TestFinancialIntelligenceDashboardSuite(unittest.TestCase):
    EXPECTED_PAGES = {
        "01-executive-overview.json": "fin-01-overview",
        "02-cashflow-budgeting.json": "fin-02-cashflow",
        "03-assets-liquidity-tax.json": "fin-03-assets",
        "04-debt-liabilities.json": "fin-04-debt",
        "05-stress-test-fire.json": "fin-05-stress-fire",
        "06-life-strategy-lenses.json": "fin-06-lenses",
        "07-emergency-fund.json": "fin-07-emergency-fund",
    }

    @classmethod
    def setUpClass(cls):
        cls.fin_dir = DASHBOARDS_JSON_DIR / "financial-intelligence"
        cls.assertTrue(cls.fin_dir.exists(), f"{cls.fin_dir} must exist")
        cls.dashboards = {}
        for filename in cls.EXPECTED_PAGES:
            path = cls.fin_dir / filename
            cls.assertTrue(path.exists(), f"Missing Financial Intelligence page: {path}")
            with open(path, "r", encoding="utf-8") as f:
                cls.dashboards[filename] = json.load(f)

    def test_legacy_monolithic_dashboard_and_generator_retired(self):
        legacy_json = self.fin_dir / "actual-budget-analytics.json"
        legacy_gen = REPO_ROOT / "tools" / "generate_actual_budget_dashboard.py"
        self.assertFalse(legacy_json.exists(), f"Legacy monolith must be retired: {legacy_json}")
        self.assertFalse(legacy_gen.exists(), f"Legacy generator must be retired: {legacy_gen}")

    def test_generator_drift_check_passes(self):
        res = subprocess.run(
            ["python3", str(REPO_ROOT / "tools" / "grafana_finance" / "generate.py"), "--check"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"generate.py --check failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}",
        )

    def test_suite_metadata_links_panel_caps_and_refresh(self):
        for filename, expected_uid in self.EXPECTED_PAGES.items():
            d = self.dashboards[filename]
            self.assertEqual(d.get("uid"), expected_uid, f"Unexpected UID in {filename}")
            self.assertIn("fin-intel", d.get("tags", []), f"{filename} missing 'fin-intel' tag")
            self.assertIn("sqlite", d.get("tags", []), f"{filename} missing 'sqlite' tag")
            self.assertEqual(d.get("refresh"), "", f"{filename} should disable aggressive background auto-refresh")

            links = d.get("links", [])
            self.assertTrue(
                any(l.get("type") == "dashboards" and "fin-intel" in l.get("tags", []) for l in links),
                f"{filename} missing shared 'fin-intel' top navigation link",
            )

            panels = d.get("panels", [])
            self.assertTrue(
                8 <= len(panels) <= 12,
                f"{filename} must have 8-12 panels for RAM/UX budget, found {len(panels)}",
            )

            for p in panels:
                desc = p.get("description", "")
                self.assertTrue(len(desc) >= 20, f"{filename} panel '{p.get('title')}' missing concise tooltip")
                if p.get("type") == "text":
                    content = p.get("options", {}).get("content", "")
                    self.assertTrue(len(content) >= 40, f"{filename} text panel '{p.get('title')}' missing markdown content")
                    continue
                targets = p.get("targets", [])
                self.assertTrue(len(targets) >= 1, f"{filename} panel '{p.get('title')}' missing SQL target")
                for t in targets:
                    self.assertIn("rawQueryText", t)
                    self.assertIn("queryText", t)
                    self.assertEqual(t["rawQueryText"], t["queryText"])
                    self.assertNotIn("POWER(", t["rawQueryText"].upper(), f"{filename} panel '{p.get('title')}' must not use POWER()")
                    self.assertNotIn("POW(", t["rawQueryText"].upper(), f"{filename} panel '{p.get('title')}' must not use POW()")
                    if p.get("type") == "timeseries":
                        self.assertIn("timeColumns", t)
                        self.assertIn("time", t["timeColumns"])
                        self.assertIn("AS time", t["rawQueryText"])
                if p.get("type") in ("piechart", "bargauge"):
                    self.assertTrue(
                        p.get("options", {}).get("reduceOptions", {}).get("values"),
                        f"{filename} panel '{p.get('title')}' must set reduceOptions.values = true",
                    )
                if p.get("type") == "gauge":
                    unit = p.get("fieldConfig", {}).get("defaults", {}).get("unit")
                    if "runway" in str(p.get("title", "")).lower():
                        self.assertEqual(
                            unit,
                            "suffix: mo",
                            f"{filename} runway gauge '{p.get('title')}' must use 'suffix: mo'",
                        )
                    else:
                        self.assertIn(
                            unit,
                            ("suffix: mo", "percent"),
                            f"{filename} gauge '{p.get('title')}' has unexpected unit '{unit}'",
                        )

    def test_all_template_variables_are_wired_into_sql(self):
        for filename, d in self.dashboards.items():
            variables = d.get("templating", {}).get("list", [])
            self.assertTrue(len(variables) >= 2, f"{filename} must define interactive template variables")
            all_sql = "\n".join(
                t.get("rawQueryText", "")
                for p in d.get("panels", [])
                for t in p.get("targets", [])
            )
            for v in variables:
                vname = v.get("name")
                self.assertTrue(
                    f"${vname}" in all_sql or f"${{{vname}}}" in all_sql,
                    f"{filename} declares unused template variable '${vname}'",
                )

    def test_no_hardcoded_fake_scorecards_or_private_paths(self):
        for filename, d in self.dashboards.items():
            blob = json.dumps(d)
            for forbidden in ("Solvent (No Deficit)", "Surplus in 7 categories", "/Users/", "Front-loaded by mortgage"):
                self.assertNotIn(forbidden, blob, f"{filename} contains forbidden literal '{forbidden}'")

    def test_all_sqlite_queries_execute_cleanly_against_enriched_fixture(self):
        import sqlite3
        import sys

        sys.path.insert(0, str(REPO_ROOT / "tests"))
        import test_financial_audit_extractor as fin_fixture  # noqa: E402

        con = sqlite3.connect(":memory:")
        fin_fixture._seed_raw_actual_schema(con)
        fin_fixture._seed_enriched_views_and_meta(con, exported_epoch=1797940800)
        cur = con.cursor()

        # Substitute every template variable with realistic values across all 6 dashboards
        var_subs = {
            "$owner": "all",
            "$tax_haircut_pct": "20",
            "$lookback_days": "90",
            "$spend_tier": "all",
            "$category_group": "__ALL__",
            "$liquidity_tier": "all",
            "$tax_treatment": "all",
            "$invest_hurdle_apr": "7.0",
            "$extra_monthly_payment": "500",
            "$job_loss_mode": "both_stop",
            "$burn_mode": "austerity_cobra",
            "$equity_drawdown_pct": "-30",
            "$realestate_drawdown_pct": "-15",
            "$sector_shock": "tech_crash",
            "$real_return_pct": "6",
            "$swr_pct": "4.0",
            "$current_age": "25",
            "$target_retirement_age": "55",
            "$retirement_annual_spend": "65000",
            "$annual_experience_budget": "5000",
            "$ef_target_months": "6",
            "$ef_burn_basis": "austerity_cobra",
        }

        executed_queries = 0
        for filename, d in self.dashboards.items():
            for v in d.get("templating", {}).get("list", []):
                if v.get("type") == "query" and v.get("query"):
                    cur.execute(v["query"])
                    executed_queries += 1

            for p in d.get("panels", []):
                for target in p.get("targets", []):
                    raw_sql = target.get("rawQueryText") or target.get("rawSql")
                    sql = raw_sql
                    for k, val in var_subs.items():
                        sql = sql.replace(k, val)
                    try:
                        rows = cur.execute(sql).fetchall()
                        executed_queries += 1
                    except Exception as e:
                        self.fail(
                            f"Query in {filename} panel {p.get('id')} ('{p.get('title')}') failed: {e}\nSQL:\n{sql}"
                        )
                    # Verify key Page 01 balance sheet accuracy (split parent NOT double-counted)
                    if filename == "01-executive-overview.json" and p.get("id") == 106:
                        self.assertAlmostEqual(rows[0][0], 412500.0, places=2)
                    if filename == "01-executive-overview.json" and p.get("id") == 107:
                        self.assertAlmostEqual(rows[0][0], 367500.0, places=2)
                    if filename == "01-executive-overview.json" and p.get("id") == 102:
                        self.assertAlmostEqual(rows[0][0], 47500.0, places=2)
                    # Verify Page 06 Coast-FIRE & 4-Lens output structure
                    if filename == "06-life-strategy-lenses.json" and p.get("id") == 606:
                        self.assertEqual(len(rows), 4, "Page 06 panel 606 must return exactly 4 strategy lenses")
                    if filename == "06-life-strategy-lenses.json" and p.get("id") == 607:
                        self.assertEqual(len(rows), 5, "Page 06 panel 607 must return 5 retirement ages (45-65)")
                    if filename == "06-life-strategy-lenses.json" and p.get("id") == 608:
                        self.assertEqual(len(rows), 4, "Page 06 panel 608 must return 4 wealth trajectory lenses")
                    if filename == "06-life-strategy-lenses.json" and p.get("id") == 609:
                        self.assertEqual(len(rows), 4, "Page 06 panel 609 must return 4 tax hygiene checks")

        self.assertGreaterEqual(executed_queries, 65, f"Expected >= 65 queries executed across 7 pages, got {executed_queries}")
        con.close()

    def test_emergency_fund_not_double_counted_in_bridge_metrics(self):
        p3 = next(p for p in self.dashboards["03-assets-liquidity-tax.json"]["panels"] if p.get("id") == 304)
        p3_sql = p3["targets"][0]["rawQueryText"]
        self.assertIn("include_in_fire_portfolio = 1", p3_sql)
        self.assertNotIn("T0_instant", p3_sql)
        self.assertNotIn("T1_near_cash", p3_sql)

        p5 = next(p for p in self.dashboards["05-stress-test-fire.json"]["panels"] if p.get("id") == 507)
        p5_sql = p5["targets"][0]["rawQueryText"]
        bridge_line = next(l for l in p5_sql.splitlines() if "bridge_usd" in l or "T2_taxable_liquid" in l)
        self.assertIn("include_in_fire_portfolio = 1", bridge_line)
        self.assertNotIn("T0_instant", bridge_line)
        self.assertNotIn("T1_near_cash", bridge_line)


class TestBTCUpDownDashboards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboards_dir = DASHBOARDS_JSON_DIR / "btcupdown"
        cls.d_file = cls.dashboards_dir / "btcupdown.json"

        cls.assertTrue(cls.d_file.exists(), f"{cls.d_file} must exist")

        with open(cls.d_file, "r", encoding="utf-8") as f:
            cls.d = json.load(f)

    def test_dashboards_metadata_and_uids(self):
        self.assertEqual(self.d.get("uid"), "btcupdown-main")
        self.assertEqual(self.d.get("title"), "BTC 15m Up/Down Trading & Telemetry Hub")
        self.assertIn("btcupdown", self.d.get("tags", []))
        self.assertEqual(len(self.d.get("panels", [])), 6)

    def test_all_sqlite_queries_execute_cleanly_against_broker_schema(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        cur = con.cursor()

        # Seed schema matching crates/data-broker/src/store.rs and crates/engine-core/src/store.rs
        cur.executescript("""
            CREATE TABLE IF NOT EXISTS cycles (
                cycle_key            TEXT PRIMARY KEY,
                producer_id          TEXT NOT NULL,
                topic                TEXT NOT NULL,
                contract_id          TEXT,
                first_seen_ms        INTEGER NOT NULL,
                last_seen_ms         INTEGER NOT NULL,
                open_strike          REAL,
                latest_spot          REAL,
                current_state        TEXT,
                locked_direction     TEXT,
                locked_confidence    REAL,
                locked_reversal_risk REAL,
                price_at_lock        REAL,
                latest_price_now     REAL,
                locked_at_ms         INTEGER,
                tick_count           INTEGER NOT NULL DEFAULT 0,
                state_change_count   INTEGER NOT NULL DEFAULT 0,
                market_status        TEXT,
                market_result        TEXT,
                settlement_price     REAL
            );

            CREATE TABLE IF NOT EXISTS raw_events (
                event_id             INTEGER PRIMARY KEY,
                producer_id          TEXT NOT NULL,
                topic                TEXT NOT NULL,
                cycle_key            TEXT,
                contract_id          TEXT,
                observed_at_ms       INTEGER NOT NULL,
                ingested_at_ms       INTEGER NOT NULL,
                is_state_change      INTEGER NOT NULL,
                normalized_json      TEXT NOT NULL,
                extra_json           TEXT NOT NULL,
                changed_fields_json  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS strategy_experiments (
                participant_id       TEXT NOT NULL,
                experiment_id        TEXT NOT NULL,
                generator_id         TEXT,
                status               TEXT NOT NULL,
                start_balance        REAL NOT NULL,
                strategies_json      TEXT NOT NULL,
                params_override_json TEXT,
                started_at_ms        INTEGER NOT NULL,
                end_at_ms            INTEGER,
                max_cycles           INTEGER,
                cycles_observed      INTEGER NOT NULL DEFAULT 0,
                drain_deadline_ms    INTEGER,
                completed_at_ms      INTEGER,
                force_closed         INTEGER NOT NULL DEFAULT 0,
                updated_at_ms        INTEGER NOT NULL,
                ingested_at_ms       INTEGER NOT NULL,
                PRIMARY KEY (participant_id, experiment_id)
            );

            CREATE TABLE IF NOT EXISTS strategy_standings (
                participant_id       TEXT NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                strategy_id          TEXT NOT NULL,
                display_label        TEXT NOT NULL,
                cash_dollars         REAL NOT NULL,
                trades               INTEGER NOT NULL,
                wins                 INTEGER NOT NULL,
                losses               INTEGER NOT NULL,
                win_rate_pct         REAL NOT NULL,
                gross_realized_pnl_dollars REAL,
                total_fees_dollars   REAL,
                realized_pnl_dollars REAL NOT NULL,
                watching_json        TEXT,
                settling_json        TEXT NOT NULL DEFAULT '[]',
                updated_at_ms        INTEGER NOT NULL,
                ingested_at_ms       INTEGER NOT NULL,
                PRIMARY KEY (participant_id, experiment_id, strategy_id)
            );

            CREATE TABLE IF NOT EXISTS strategy_trades (
                participant_id       TEXT NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                strategy_id          TEXT NOT NULL,
                trade_id             INTEGER NOT NULL,
                cycle_id             TEXT NOT NULL,
                ticker               TEXT NOT NULL,
                side                 TEXT NOT NULL,
                venue_id             TEXT,
                contracts            INTEGER NOT NULL,
                entry_price          REAL NOT NULL,
                entry_fee            REAL,
                cost                 REAL NOT NULL,
                status               TEXT NOT NULL,
                exit_reason          TEXT,
                exit_price           REAL,
                exit_fee             REAL,
                total_fee            REAL,
                gross_pnl            REAL,
                pnl                  REAL,
                won                  INTEGER,
                opened_at_ms         INTEGER NOT NULL,
                closed_at_ms         INTEGER,
                ingested_at_ms       INTEGER NOT NULL,
                PRIMARY KEY (participant_id, experiment_id, strategy_id, trade_id)
            );

            CREATE TABLE IF NOT EXISTS strategy_outputs (
                participant_id       TEXT NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                output_id            INTEGER NOT NULL,
                strategy_id          TEXT NOT NULL,
                cycle_key            TEXT NOT NULL,
                ts_ms                INTEGER NOT NULL,
                output_kind          TEXT NOT NULL,
                log_line             TEXT NOT NULL,
                payload_json         TEXT NOT NULL,
                ingested_at_ms       INTEGER NOT NULL,
                PRIMARY KEY (participant_id, experiment_id, output_id, strategy_id, ts_ms)
            );

            CREATE TABLE IF NOT EXISTS experiments (
                experiment_id        TEXT PRIMARY KEY,
                generator_id         TEXT,
                status               TEXT NOT NULL,
                start_balance        REAL NOT NULL,
                strategies_json      TEXT NOT NULL,
                params_override_json TEXT,
                started_at_ms        INTEGER NOT NULL,
                end_at_ms            INTEGER,
                max_cycles           INTEGER,
                cycles_observed      INTEGER NOT NULL DEFAULT 0,
                drain_deadline_ms    INTEGER,
                completed_at_ms      INTEGER,
                force_closed         INTEGER NOT NULL DEFAULT 0,
                updated_at_ms        INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS strategy_books (
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                strategy_id          TEXT NOT NULL,
                display_label        TEXT NOT NULL,
                cash                 REAL NOT NULL,
                trades               INTEGER NOT NULL DEFAULT 0,
                wins                 INTEGER NOT NULL DEFAULT 0,
                losses               INTEGER NOT NULL DEFAULT 0,
                gross_realized       REAL NOT NULL DEFAULT 0.0,
                total_fees           REAL NOT NULL DEFAULT 0.0,
                realized             REAL NOT NULL DEFAULT 0.0,
                watching_json        TEXT,
                settling_json        TEXT NOT NULL DEFAULT '[]',
                updated_at_ms        INTEGER NOT NULL,
                PRIMARY KEY (experiment_id, strategy_id)
            );

            CREATE TABLE IF NOT EXISTS raw_trades (
                trade_id             INTEGER NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                strategy_id          TEXT NOT NULL,
                cycle_id             TEXT NOT NULL,
                ticker               TEXT NOT NULL,
                side                 TEXT NOT NULL,
                venue_id             TEXT NOT NULL DEFAULT 'kalshi',
                confidence           REAL,
                contracts            INTEGER NOT NULL,
                entry_price          REAL NOT NULL,
                entry_fee            REAL NOT NULL,
                cost                 REAL NOT NULL,
                limit_at             REAL,
                stop_at              REAL,
                status               TEXT NOT NULL,
                exit_reason          TEXT,
                exit_price           REAL,
                exit_fee             REAL,
                total_fee            REAL NOT NULL DEFAULT 0.0,
                proceeds             REAL,
                gross_pnl            REAL,
                pnl                  REAL,
                won                  INTEGER,
                opened_at_ms         INTEGER NOT NULL,
                closed_at_ms         INTEGER,
                PRIMARY KEY (experiment_id, trade_id)
            );

            CREATE TABLE IF NOT EXISTS policy_outputs (
                output_id            INTEGER NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT 'default',
                strategy_id          TEXT NOT NULL,
                cycle_key            TEXT NOT NULL,
                ts_ms                INTEGER NOT NULL,
                output_kind          TEXT NOT NULL,
                log_line             TEXT NOT NULL,
                payload_json         TEXT NOT NULL,
                PRIMARY KEY (experiment_id, output_id)
            );

            CREATE TABLE IF NOT EXISTS action_sinks (
                sink_id              TEXT PRIMARY KEY,
                sink_type            TEXT NOT NULL,
                experiment_id        TEXT NOT NULL DEFAULT '*',
                strategy_name        TEXT NOT NULL DEFAULT '*',
                max_contracts        INTEGER,
                max_notional_dollars REAL,
                dry_run              INTEGER NOT NULL DEFAULT 1,
                venue_fee_model_json TEXT NOT NULL,
                enabled              INTEGER NOT NULL DEFAULT 1,
                created_at_ms        INTEGER NOT NULL,
                updated_at_ms        INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS action_executions (
                execution_id        INTEGER PRIMARY KEY AUTOINCREMENT,
                sink_id             TEXT NOT NULL,
                experiment_id       TEXT NOT NULL,
                strategy_name       TEXT NOT NULL,
                cycle_id            TEXT NOT NULL,
                ticker              TEXT NOT NULL,
                side                TEXT NOT NULL,
                action_type         TEXT NOT NULL,
                requested_contracts INTEGER NOT NULL,
                executed_contracts  INTEGER NOT NULL,
                price               REAL NOT NULL,
                notional_dollars    REAL NOT NULL,
                fee_dollars         REAL NOT NULL,
                status              TEXT NOT NULL,
                reason              TEXT,
                external_order_id   TEXT,
                created_at_ms       INTEGER NOT NULL
            );

            DROP VIEW IF EXISTS v_grafana_experiments;
            CREATE VIEW v_grafana_experiments AS
            SELECT
                participant_id, experiment_id, generator_id, status, start_balance,
                strategies_json, params_override_json, started_at_ms, end_at_ms,
                max_cycles, cycles_observed, drain_deadline_ms, completed_at_ms,
                force_closed, updated_at_ms, ingested_at_ms
            FROM strategy_experiments
            UNION ALL
            SELECT
                'local' AS participant_id, e.experiment_id, e.generator_id, e.status, e.start_balance,
                e.strategies_json, e.params_override_json, e.started_at_ms, e.end_at_ms,
                e.max_cycles, e.cycles_observed, e.drain_deadline_ms, e.completed_at_ms,
                e.force_closed, e.updated_at_ms, e.updated_at_ms AS ingested_at_ms
            FROM experiments e
            WHERE NOT EXISTS (
                SELECT 1 FROM strategy_experiments se
                WHERE se.participant_id = 'local' AND se.experiment_id = e.experiment_id
            );

            DROP VIEW IF EXISTS v_grafana_standings;
            CREATE VIEW v_grafana_standings AS
            SELECT
                participant_id, experiment_id, strategy_id, display_label, cash_dollars,
                trades, wins, losses, win_rate_pct, gross_realized_pnl_dollars,
                total_fees_dollars, realized_pnl_dollars, watching_json, settling_json,
                updated_at_ms, ingested_at_ms
            FROM strategy_standings
            UNION ALL
            SELECT
                'local' AS participant_id, b.experiment_id, b.strategy_id, b.display_label,
                b.cash AS cash_dollars, b.trades, b.wins, b.losses,
                CASE WHEN (b.wins + b.losses) > 0 THEN ROUND(100.0 * b.wins / (b.wins + b.losses), 1) ELSE 0.0 END AS win_rate_pct,
                b.gross_realized AS gross_realized_pnl_dollars, b.total_fees AS total_fees_dollars,
                b.realized AS realized_pnl_dollars, b.watching_json, b.settling_json,
                b.updated_at_ms, b.updated_at_ms AS ingested_at_ms
            FROM strategy_books b
            WHERE NOT EXISTS (
                SELECT 1 FROM strategy_standings ss
                WHERE ss.participant_id = 'local' AND ss.experiment_id = b.experiment_id AND ss.strategy_id = b.strategy_id
            );

            DROP VIEW IF EXISTS v_grafana_trades;
            CREATE VIEW v_grafana_trades AS
            SELECT
                participant_id, experiment_id, strategy_id, trade_id, cycle_id,
                ticker, side, venue_id, contracts, entry_price, entry_fee, cost,
                status, exit_reason, exit_price, exit_fee, total_fee, gross_pnl,
                pnl, won, opened_at_ms, closed_at_ms, ingested_at_ms
            FROM strategy_trades
            UNION ALL
            SELECT
                'local' AS participant_id, r.experiment_id, r.strategy_id, r.trade_id, r.cycle_id,
                r.ticker, r.side, r.venue_id, r.contracts, r.entry_price, r.entry_fee, r.cost,
                r.status, r.exit_reason, r.exit_price, r.exit_fee, r.total_fee, r.gross_pnl,
                r.pnl, r.won, r.opened_at_ms, r.closed_at_ms, r.closed_at_ms AS ingested_at_ms
            FROM raw_trades r
            WHERE NOT EXISTS (
                SELECT 1 FROM strategy_trades st
                WHERE st.participant_id = 'local' AND st.experiment_id = r.experiment_id AND st.strategy_id = r.strategy_id AND st.trade_id = r.trade_id
            );

            DROP VIEW IF EXISTS v_grafana_outputs;
            CREATE VIEW v_grafana_outputs AS
            SELECT
                participant_id, experiment_id, strategy_id, output_id, cycle_key,
                ts_ms, output_kind, log_line, payload_json, ingested_at_ms
            FROM strategy_outputs
            UNION ALL
            SELECT
                'local' AS participant_id, p.experiment_id, p.strategy_id, p.output_id, p.cycle_key,
                p.ts_ms, p.output_kind, p.log_line, p.payload_json, p.ts_ms AS ingested_at_ms
            FROM policy_outputs p
            WHERE NOT EXISTS (
                SELECT 1 FROM strategy_outputs so
                WHERE so.participant_id = 'local' AND so.experiment_id = p.experiment_id AND so.output_id = p.output_id
            );
        """)

        def substitute_macros_and_vars(sql: str) -> str:
            defaults = {
                "participant": "All",
                "strategy": "All",
                "experiment": "All",
                "experiment_status": "all",
                "min_trades": "0",
            }
            s = re.sub(r"\$__timeFilter\((.*?)\)", r"(\1 >= 0)", sql)
            s = re.sub(r"\$__time\((.*?)\)", r"\1", s)
            s = re.sub(r"\$__timeGroup\((.*?),.*?\)", r"((\1 / 900000) * 900000)", s)
            s = re.sub(r"\$__unixEpochFrom\(\)", "0", s)
            s = re.sub(r"\$__unixEpochTo\(\)", "9999999999", s)
            for k in sorted(defaults.keys(), key=len, reverse=True):
                s = s.replace(f"${k}", defaults[k])
            return s

        total_queries = 0
        import re

        # 1. Audit template variables
        for var in self.d.get("templating", {}).get("list", []):
            v_type = var.get("type")
            v_query = var.get("query")
            if v_type == "query" and isinstance(v_query, str) and v_query.strip():
                total_queries += 1
                sub_sql = substitute_macros_and_vars(v_query)
                try:
                    cur.execute(sub_sql)
                except Exception as e:
                    self.fail(f"Template variable query failed: {sub_sql}\nError: {e}")

        # 2. Audit panel targets
        for p in self.d.get("panels", []):
            for target in p.get("targets", []):
                raw_sql = target.get("rawSql") or target.get("query") or target.get("rawQueryText")
                if isinstance(raw_sql, str) and raw_sql.strip():
                    total_queries += 1
                    sub_sql = substitute_macros_and_vars(raw_sql)
                    try:
                        cur.execute(sub_sql)
                    except Exception as e:
                        self.fail(f"Panel '{p.get('title')}' in '{self.d.get('title')}' failed SQL:\n{sub_sql}\nError: {e}")

        self.assertEqual(total_queries, 9, f"Expected 9 SQL queries across 6 panels and variables, got {total_queries}")


class TestGrafanaFolderAcls(unittest.TestCase):
    def test_enforce_folder_acls_default_deny(self):
        import tempfile
        import sqlite3
        from monitoring.grafana.enforce_folder_acls import enforce_acls

        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            db_path = Path(tmp.name)
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()
            cur.executescript("""
                CREATE TABLE dashboard (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uid TEXT,
                    title TEXT,
                    is_folder INTEGER DEFAULT 0,
                    folder_id INTEGER DEFAULT 0,
                    has_acl INTEGER DEFAULT 0,
                    org_id INTEGER DEFAULT 1
                );
                CREATE TABLE dashboard_acl (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    org_id INTEGER NOT NULL,
                    dashboard_id INTEGER NOT NULL,
                    user_id INTEGER NULL,
                    team_id INTEGER NULL,
                    permission INTEGER NOT NULL DEFAULT 4,
                    role TEXT NULL,
                    created DATETIME NOT NULL,
                    updated DATETIME NOT NULL
                );
                CREATE TABLE role (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL
                );
                CREATE TABLE permission (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    scope TEXT NOT NULL
                );

                -- Initial state: global permissions
                INSERT INTO dashboard_acl (org_id, dashboard_id, permission, role, created, updated) VALUES
                    (1, -1, 1, 'Viewer', '2026-01-01', '2026-01-01'),
                    (1, -1, 2, 'Editor', '2026-01-01', '2026-01-01');

                -- Initial folders & child dashboard
                INSERT INTO dashboard (id, uid, title, is_folder, folder_id, org_id) VALUES
                    (10, 'infrastructure', 'Infrastructure', 1, 0, 1),
                    (11, 'financial-intelligence', 'Financial Intelligence', 1, 0, 1),
                    (12, 'btcupdown', 'BTC Up/Down', 1, 0, 1),
                    (20, 'infra-dash', 'Host Metrics', 0, 10, 1);

                -- Initial RBAC roles & permissions
                INSERT INTO role (id, name) VALUES (1, 'managed:builtins:viewer:permissions');
                INSERT INTO permission (role_id, action, scope) VALUES
                    (1, 'folders:read', 'folders:uid:infrastructure'),
                    (1, 'dashboards:read', 'folders:uid:infrastructure'),
                    (1, 'folders:read', 'folders:uid:btcupdown'),
                    (1, 'dashboards:read', 'folders:uid:btcupdown'),
                    (1, 'datasources:query', 'datasources:uid:actual-sqlite');
            """)
            conn.commit()
            conn.close()

            results = enforce_acls(db_path)
            self.assertEqual(results["global_viewers_removed"], 1)
            self.assertEqual(results["viewer_rbac_permissions_pruned"], 3)

            conn = sqlite3.connect(db_path)
            cur = conn.cursor()

            # Verify has_acl: 1 for folders, 0 for child dashboards
            cur.execute("SELECT id, has_acl FROM dashboard ORDER BY id")
            dash_acls = dict(cur.fetchall())
            self.assertEqual(dash_acls[10], 1)
            self.assertEqual(dash_acls[11], 1)
            self.assertEqual(dash_acls[12], 1)
            self.assertEqual(dash_acls[20], 0)

            # Global check: no Viewer permission on dashboard_id = -1
            cur.execute("SELECT * FROM dashboard_acl WHERE dashboard_id = -1 AND role = 'Viewer'")
            self.assertIsNone(cur.fetchone())

            # Infrastructure: Editor (2) and Admin (4) only
            cur.execute("SELECT role, permission FROM dashboard_acl WHERE dashboard_id = 10")
            infra_acls = dict(cur.fetchall())
            self.assertNotIn("Viewer", infra_acls)
            self.assertEqual(infra_acls.get("Editor"), 2)
            self.assertEqual(infra_acls.get("Admin"), 4)

            # Financial Intelligence: Editor (2) and Admin (4) only
            cur.execute("SELECT role, permission FROM dashboard_acl WHERE dashboard_id = 11")
            fin_acls = dict(cur.fetchall())
            self.assertNotIn("Viewer", fin_acls)
            self.assertEqual(fin_acls.get("Editor"), 2)

            # BTC Up/Down: Viewer (1), Editor (2), and Admin (4)
            cur.execute("SELECT role, permission FROM dashboard_acl WHERE dashboard_id = 12")
            btc_acls = dict(cur.fetchall())
            self.assertEqual(btc_acls.get("Viewer"), 1)
            self.assertEqual(btc_acls.get("Editor"), 2)
            self.assertEqual(btc_acls.get("Admin"), 4)

            # RBAC permission check: Viewer only retains btcupdown
            cur.execute("SELECT action, scope FROM permission WHERE role_id = 1")
            viewer_perms = cur.fetchall()
            self.assertEqual(len(viewer_perms), 2)
            self.assertTrue(all(p[1] == "folders:uid:btcupdown" for p in viewer_perms))

            conn.close()


if __name__ == "__main__":
    unittest.main()
