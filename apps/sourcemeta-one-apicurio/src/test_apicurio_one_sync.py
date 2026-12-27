#!/usr/bin/env python3
"""Unit tests for apicurio_one_sync."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

import apicurio_one_sync as mod


class FakeApicurioClient:
    """In-memory stub of ApicurioClient for deterministic unit tests."""

    def __init__(
        self,
        groups: list[mod.GroupMetadata],
        group_artifacts: dict[str, list[dict]],
        labeled_artifacts: dict[str, list[dict]],
        branches: dict[tuple[str, str], list[str]],
        contents: dict[tuple[str, str, str], bytes],
    ) -> None:
        self._groups = groups
        self._group_artifacts = group_artifacts
        self._labeled_artifacts = labeled_artifacts
        self._branches = branches
        self._contents = contents

    def list_groups(self) -> list[mod.GroupMetadata]:
        return list(self._groups)

    def get_group(self, group_id: str) -> mod.GroupMetadata | None:
        for grp in self._groups:
            if grp.group_id == group_id:
                return grp
        return None

    def list_group_artifacts(self, group_id: str) -> list[dict]:
        return list(self._group_artifacts.get(group_id, []))

    def search_artifacts_by_selector(
        self, selector: mod.LabelSelector
    ) -> list[dict]:
        return list(self._labeled_artifacts.get(selector.to_query_param(), []))

    def list_branches(self, group_id: str, artifact_id: str) -> list[str]:
        return list(self._branches.get((group_id, artifact_id), []))

    def fetch_branch_content(
        self, group_id: str, artifact_id: str, branch: str
    ) -> bytes:
        return self._contents[(group_id, artifact_id, branch)]


class TestApicurioOneSync(unittest.TestCase):
    """Tests discovery, label selectors, config building, and fail-safe."""

    def setUp(self) -> None:
        self.logger = mod.setup_logging("CRITICAL")
        self.tmp = tempfile.TemporaryDirectory()
        self.config = mod.Config(
            apicurio_url="http://apicurio:8080",
            public_url="https://schemas.astrateam.net",
            public_labels=mod.parse_label_selectors(
                "visibility=public,catalog=partner,public"
            ),
            public_groups=(),
            work_dir=Path(self.tmp.name),
            action_title="Registry",
            action_url="https://registry.astrateam.net",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_label_selectors(self) -> None:
        selectors = mod.parse_label_selectors(
            "visibility=public, partner:yes, public"
        )
        self.assertEqual(
            selectors,
            (
                mod.LabelSelector("visibility", "public"),
                mod.LabelSelector("partner", "yes"),
                mod.LabelSelector("public", None),
            ),
        )
        self.assertTrue(selectors[0].matches({"visibility": "public"}))
        self.assertFalse(selectors[0].matches({"visibility": "private"}))
        self.assertTrue(selectors[2].matches({"public": ""}))
        self.assertTrue(selectors[2].matches({"public": "true"}))
        self.assertFalse(selectors[2].matches({"other": "true"}))

    def test_discover_purely_by_public_labels(self) -> None:
        schema_metis = json.dumps(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": (
                    "https://schemas.astrateam.net/"
                    "metis/v1/bank-template.schema.json"
                ),
                "type": "object",
            }
        ).encode()
        schema_foreign = json.dumps(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": "https://foreign.example.com/order.json",
                "type": "object",
            }
        ).encode()

        client = FakeApicurioClient(
            groups=[
                mod.GroupMetadata(
                    "metis", "Metis schemas", {"visibility": "public"}
                ),
                mod.GroupMetadata(
                    "private-team", "Private", {"visibility": "private"}
                ),
                mod.GroupMetadata(
                    "partner-api", "Partner schemas", {"catalog": "partner"}
                ),
            ],
            group_artifacts={
                "metis": [
                    {"artifactId": "bank-template", "artifactType": "JSON"},
                    {"artifactId": "index", "artifactType": "JSON"},
                ],
                "partner-api": [
                    {"artifactId": "invoice", "artifactType": "JSON"},
                ],
            },
            labeled_artifacts={
                "public": [
                    {
                        "groupId": "private-team",
                        "artifactId": "shared-order",
                        "artifactType": "JSON",
                    }
                ],
            },
            branches={
                ("metis", "bank-template"): ["v1", "1.x", "latest"],
                ("partner-api", "invoice"): ["latest"],
                ("private-team", "shared-order"): ["v1", "latest"],
            },
            contents={
                ("metis", "bank-template", "v1"): schema_metis,
                ("partner-api", "invoice", "latest"): schema_metis,
                ("private-team", "shared-order", "v1"): schema_foreign,
            },
        )

        groups, docs = mod.discover_public_schemas(
            client, self.config, self.logger
        )
        self.assertEqual(
            sorted(groups), ["metis", "partner-api", "private-team"]
        )
        paths = [(d.group_id, d.relative_path) for d in docs]
        self.assertEqual(
            paths,
            [
                ("metis", "v1/bank-template.schema.json"),
                ("partner-api", "invoice.schema.json"),
                ("private-team", "v1/shared-order.schema.json"),
            ],
        )

        rebased = json.loads(docs[2].content.decode())
        self.assertEqual(
            rebased["$id"],
            "https://schemas.astrateam.net/"
            "private-team/v1/shared-order.schema.json",
        )
        self.assertEqual(docs[0].content, schema_metis)

    def test_build_one_config_and_hash_stability(self) -> None:
        groups = {"metis": mod.GroupMetadata("metis", "Metis memory schemas")}
        docs = [
            mod.SchemaDocument(
                group_id="metis",
                artifact_id="bank-template",
                branch="v1",
                artifact_type="JSON",
                relative_path="v1/bank-template.schema.json",
                content=b'{"type":"object"}',
            )
        ]
        one_cfg = mod.build_one_config(self.config, groups)
        self.assertEqual(one_cfg["url"], "https://schemas.astrateam.net")
        self.assertEqual(
            one_cfg["html"]["action"]["url"], "https://registry.astrateam.net"
        )
        self.assertIn("custom-brand-footer", one_cfg["html"]["head"])
        self.assertEqual(
            one_cfg["contents"]["metis"]["baseUri"],
            "https://schemas.astrateam.net/metis",
        )
        h1 = mod.compute_snapshot_hash(one_cfg, docs)
        h2 = mod.compute_snapshot_hash(one_cfg, docs)
        self.assertEqual(h1, h2)

    def test_sync_controller_fail_safe_on_index_error(self) -> None:
        client = FakeApicurioClient(
            groups=[
                mod.GroupMetadata("metis", "Metis", {"visibility": "public"})
            ],
            group_artifacts={
                "metis": [{"artifactId": "a", "artifactType": "JSON"}]
            },
            labeled_artifacts={},
            branches={("metis", "a"): ["v1"]},
            contents={("metis", "a", "v1"): b'{"type":"object"}'},
        )
        supervisor = MagicMock()
        supervisor.is_healthy.return_value = True
        supervisor.next_slot_dir.return_value = (
            "slot-a",
            Path(self.tmp.name) / "output" / "slot-a",
        )
        supervisor.run_index.side_effect = RuntimeError("bad schema")

        state = mod.SyncState(snapshot_sha256="oldhash")
        ctrl = mod.SyncController(
            self.config, client, supervisor, state, self.logger
        )
        changed = ctrl.sync_once(force=True)
        self.assertFalse(changed)
        self.assertEqual(state.snapshot_sha256, "oldhash")
        self.assertEqual(state.sync_errors_total, 1)
        self.assertIn("bad schema", state.last_error or "")
        supervisor.switch_to.assert_not_called()

    def test_filter_search_results_and_catalog_entries(self) -> None:
        raw = [
            {"path": "/self/v1/schemas/api/search/response", "title": "Self"},
            {"path": "/aios/v1/aios-flow", "title": "AIOS Flow"},
            {"path": "/self/v1/schemas/mcp/call", "title": "MCP"},
            {"path": "/metis/v1/bank-template", "title": "Bank Template"},
        ]
        cleaned = mod.filter_search_results(raw, limit=1)
        self.assertEqual(cleaned, [{"path": "/aios/v1/aios-flow", "title": "AIOS Flow"}])
        cleaned_all = mod.filter_search_results(raw, limit=10)
        self.assertEqual([e["path"] for e in cleaned_all], [
            "/aios/v1/aios-flow",
            "/metis/v1/bank-template",
        ])

        docs = [
            mod.SchemaDocument(
                group_id="aios",
                artifact_id="aios-flow",
                branch="v1",
                artifact_type="JSON",
                relative_path="v1/aios-flow.schema.json",
                content=b"{}",
            ),
            mod.SchemaDocument(
                group_id="misc",
                artifact_id="simple",
                branch="latest",
                artifact_type="JSON",
                relative_path="simple.schema.json",
                content=b"{}",
            ),
        ]
        entries = mod.build_catalog_entries("https://schemas.astrateam.net", docs)
        self.assertEqual(entries[0]["portalUrl"], "https://schemas.astrateam.net/aios/v1/aios-flow")
        self.assertEqual(
            entries[0]["schemaUrl"],
            "https://schemas.astrateam.net/aios/v1/aios-flow.schema.json",
        )
        self.assertEqual(
            entries[0]["bundleUrl"],
            "https://schemas.astrateam.net/aios/v1/aios-flow.json?bundle=1",
        )
        self.assertEqual(entries[1]["portalUrl"], "https://schemas.astrateam.net/misc/simple")
        self.assertNotIn("docsUrl", entries[0])

        openapi_docs = [
            mod.SchemaDocument(
                group_id="playground",
                artifact_id="payments-api",
                branch="v1",
                artifact_type="OPENAPI",
                relative_path="v1/payments-api.json",
                content=b'{"openapi":"3.0.3"}',
            )
        ]
        openapi_entries = mod.build_catalog_entries(
            "https://schemas.astrateam.net", openapi_docs
        )
        self.assertEqual(
            openapi_entries[0]["docsUrl"],
            "https://schemas.astrateam.net/docs/playground/v1/payments-api",
        )

    def test_scalar_docs_rendering_and_path_validation(self) -> None:
        self.assertTrue(mod.is_valid_doc_path("/playground/v1/payments-api"))
        self.assertTrue(mod.is_valid_doc_path("/metis/payments-api"))
        self.assertFalse(mod.is_valid_doc_path("/self/v1/api/search"))
        self.assertFalse(mod.is_valid_doc_path("/../etc/passwd"))
        self.assertFalse(mod.is_valid_doc_path("/onlyone"))

        embedded_html = mod.render_scalar_docs_html(
            self.config, "/playground/v1/payments-api", embedded=True
        )
        self.assertIn('/assets/scalar.js', embedded_html)
        self.assertIn('"forceDarkModeState": "light"', embedded_html)
        self.assertIn('"hideDarkModeToggle": true', embedded_html)
        self.assertIn(
            '"url": "/playground/v1/payments-api.json?bundle=1"', embedded_html
        )
        self.assertNotIn("<header", embedded_html)

        standalone_html = mod.render_scalar_docs_html(
            self.config, "/playground/v1/payments-api", embedded=False
        )
        self.assertIn("<header", standalone_html)
        self.assertIn("Back to Schema", standalone_html)
        self.assertIn('"hideDarkModeToggle": false', standalone_html)

        head = mod.build_html_head(self.config)
        self.assertIn("API Reference", head)
        self.assertIn("Fullscreen Docs", head)

    def test_prometheus_metrics_output(self) -> None:
        state = mod.SyncState(
            collections=["aios", "metis"],
            schemas=["metis/v1/bank-template.schema.json"],
            sync_runs_total=5,
            sync_errors_total=1,
            reloads_total=2,
            last_index_duration_seconds=0.125,
            last_success_at=1700000000.0,
        )
        text = mod.format_metrics(state, server_up=True)
        self.assertIn("apicurio_one_sync_schemas 1", text)
        self.assertIn("apicurio_one_sync_collections 2", text)
        self.assertIn("apicurio_one_sync_server_up 1", text)


if __name__ == "__main__":
    unittest.main()
