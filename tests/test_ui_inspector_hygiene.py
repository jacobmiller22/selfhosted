#!/usr/bin/env python3
"""
Repository hygiene and contract tests for tools/ui-inspector/ and
.agents/skills/financial-ui-inspector/SKILL.md.
"""

import json
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_DIR = REPO_ROOT / "tools" / "ui-inspector"
SKILL_FILE = REPO_ROOT / ".agents" / "skills" / "financial-ui-inspector" / "SKILL.md"


class TestUiInspectorStructureAndHygiene(unittest.TestCase):
    def test_required_files_exist(self):
        expected = [
            TOOL_DIR / "package.json",
            TOOL_DIR / "tsconfig.json",
            TOOL_DIR / ".env.example",
            TOOL_DIR / "README.md",
            TOOL_DIR / "src" / "cli.ts",
            TOOL_DIR / "src" / "config.ts",
            TOOL_DIR / "src" / "browser.ts",
            TOOL_DIR / "src" / "bundle.ts",
            TOOL_DIR / "src" / "types.ts",
            TOOL_DIR / "src" / "auth" / "grafana-auth.ts",
            TOOL_DIR / "src" / "auth" / "actual-auth.ts",
            TOOL_DIR / "src" / "capture" / "grafana.ts",
            TOOL_DIR / "src" / "capture" / "actual.ts",
            TOOL_DIR / "src" / "reconcile" / "ground-truth.ts",
            TOOL_DIR / "src" / "reconcile" / "metric-registry.ts",
            TOOL_DIR / "src" / "reconcile" / "engine.ts",
            TOOL_DIR / "tests" / "unit.test.ts",
            TOOL_DIR / "tests" / "mock-playwright.test.ts",
            SKILL_FILE,
        ]
        for path in expected:
            self.assertTrue(path.exists(), f"Missing expected file: {path}")

    def test_package_json_uses_esm_playwright_core_and_sqlite_override(self):
        pkg = json.loads((TOOL_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg.get("type"), "module")
        deps = pkg.get("dependencies", {})
        self.assertIn("playwright-core", deps)
        self.assertIn("@actual-app/api", deps)
        self.assertIn("better-sqlite3", deps)
        self.assertIn("commander", deps)
        self.assertIn("build", pkg.get("scripts", {}))
        self.assertIn("test", pkg.get("scripts", {}))

    def test_env_example_has_required_keys_and_no_real_secrets(self):
        env_text = (TOOL_DIR / ".env.example").read_text(encoding="utf-8")
        for key in [
            "GRAFANA_URL=",
            "GRAFANA_USER=",
            "GRAFANA_PASSWORD=",
            "GRAFANA_FOLDER=",
            "ACTUAL_SERVER_URL=",
            "ACTUAL_PASSWORD=",
            "ACTUAL_SYNC_ID=",
            "UI_INSPECTOR_OUTPUT_DIR=",
        ]:
            self.assertIn(key, env_text, f".env.example missing key {key}")

        # Must point to remote HTTPS ingress, never localhost
        self.assertIn("https://monitoring.cloud.jacobmiller22.com", env_text)
        self.assertIn("https://budget.cloud.jacobmiller22.com", env_text)
        self.assertNotIn("localhost", env_text)
        # Must not contain real Grafana service tokens or JWTs
        self.assertNotIn("glsa_", env_text)
        self.assertNotIn("eyJ", env_text)

    def test_skill_frontmatter_and_core_sections(self):
        text = SKILL_FILE.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"), "SKILL.md must start with YAML frontmatter")
        self.assertIn("name: financial-ui-inspector", text)
        self.assertIn("description:", text)
        for required_phrase in [
            "audit-bundle",
            "manifest.json",
            "reconciliation_diff.json",
            "reconciliation_report.md",
            "4-Point",
            "financial-planner",
            "Read-Only",
        ]:
            self.assertIn(required_phrase, text, f"SKILL.md missing required section/term: {required_phrase}")

    def test_no_runtime_artifacts_or_secrets_tracked_in_git(self):
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        tracked = proc.stdout.splitlines()
        forbidden = [
            f
            for f in tracked
            if f.startswith(".artifacts/")
            or "/.auth/" in f
            or f.endswith("storageState.json")
            or f.endswith(".env.local")
            or (f.startswith("tools/ui-inspector/") and (f.endswith(".sqlite") or f.endswith(".png")))
        ]
        self.assertEqual(forbidden, [], f"Forbidden runtime/secret files tracked in git: {forbidden}")


if __name__ == "__main__":
    unittest.main()
