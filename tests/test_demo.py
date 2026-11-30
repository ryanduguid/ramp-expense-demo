import io
import json
import runpy
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from unittest.mock import mock_open, patch

import ramp_client
import deductibility_check
import oa_client
import pipeline
from oa_client import OAClient


ROOT = Path(pipeline.__file__).resolve().parent


class DemoTests(unittest.TestCase):
    def test_expense_categories_and_unknown_categories(self):
        cases = [
            ("GB", "staff event", "staff_entertainment"),
            ("GB", "office supplies", "office_supplies"),
            ("GB", "hotel", "travel"),
            ("GB", "unlabelled", None),
            ("US", "software subscription", "software"),
            ("US", "hotel", "travel"),
            ("US", "unlabelled", None),
        ]
        for jurisdiction, category, expected in cases:
            with self.subTest(jurisdiction=jurisdiction, category=category):
                self.assertEqual(deductibility_check.classify(jurisdiction, category, "", ""), expected)

    def test_missing_rule_and_conditional_rule_remain_advisory(self):
        facts = {"jurisdiction": "GB", "ramp_category": "staff event", "memo": "", "merchant": ""}
        unmatched = deductibility_check.check(facts, {})
        self.assertEqual(unmatched["status"], "info")
        self.assertIn("Outside this demo", unmatched["headline"])
        rule = {"deductible": "conditional", "basis": "Verify attendance.", "vat_recoverable": True}
        conditional = deductibility_check.check(facts, {"rules": {"staff_entertainment": rule}})
        self.assertEqual(conditional["status"], "info")
        self.assertIn("Verify attendance", conditional["detail"])

    def test_offline_cli_renders_bundled_data(self):
        script = str(ROOT / "pipeline.py")
        client = OAClient(token=None)
        bundled = ROOT / "samples" / "transactions.json"
        fixture = json.loads(bundled.read_text(encoding="utf-8"))[0]
        fixture["merchant_name"] = "Croft Manor"
        with (
            TemporaryDirectory() as directory,
            patch.object(oa_client, "OAClient", return_value=client),
            patch.object(pipeline, "OAClient", return_value=client),
            patch.multiple(ramp_client, RAMP_CLIENT_ID="", RAMP_CLIENT_SECRET=""),
            patch("urllib.request.urlopen", side_effect=AssertionError("Network forbidden")),
        ):
            with (
                redirect_stdout(io.StringIO()) as default,
                patch.object(sys, "argv", [script]),
                self.assertRaises(SystemExit) as exit_status,
            ):
                runpy.run_path(script, run_name="__main__")
            self.assertEqual(exit_status.exception.code, 0)
            explicit = Path(directory) / "custom.json"
            explicit.write_text(json.dumps(fixture), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as custom:
                self.assertEqual(pipeline.main([script, str(explicit)]), 0)
        self.assertIn("[MOCK", default.getvalue())
        self.assertIn("💳", default.getvalue())
        self.assertIn("OpenAccountants →", default.getvalue())
        self.assertIn("Croft Manor", custom.getvalue())

    def test_provider_selection_passes_through_the_extracted_records(self):
        fixture = json.loads((ROOT / "samples" / "transactions.json").read_text(encoding="utf-8"))
        with (
            patch.multiple(ramp_client, RAMP_CLIENT_ID="fixture", RAMP_CLIENT_SECRET="fixture"),
            patch.object(ramp_client, "_extract_live", return_value=fixture) as extract,
        ):
            self.assertEqual(ramp_client.extract("ignored.json"), fixture)
        extract.assert_called_once_with()

    def test_adapter_decodes_both_response_formats(self):
        client = OAClient(token="fixture", url="https://example.invalid")
        replies = [
            {"result": {"structuredContent": {"skills_to_load": ["sample"]}}},
            {"result": {"content": [{"text": '{"rules": {}}'}]}},
        ]
        with patch("urllib.request.urlopen", side_effect=[io.BytesIO(json.dumps(reply).encode()) for reply in replies]) as url:
            self.assertEqual(client.start("sample", "US"), {"skills_to_load": ["sample"]})
            self.assertEqual(client.get_skill("sample"), {"rules": {}})
        payloads = [json.loads(call.args[0].data) for call in url.call_args_list]
        self.assertEqual([body["id"] for body in payloads], [1, 2])
        self.assertEqual([body["params"]["name"] for body in payloads], ["start", "get_skill"])

    def test_adapter_reports_transport_and_rpc_errors(self):
        client = OAClient(token="fixture", url="https://example.invalid")
        unavailable = HTTPError(client.url, 503, "Unavailable", {}, io.BytesIO(b"Try again"))
        self.addCleanup(unavailable.close)
        with patch("urllib.request.urlopen", side_effect=unavailable):
            with self.assertRaisesRegex(RuntimeError, "OA MCP HTTP 503"):
                client.start("sample", "US")
        response = io.BytesIO(b'{"error": {"code": -32603}}')
        with patch("urllib.request.urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "OA MCP error"):
                client.get_skill("sample")

    def test_svg_escapes_text_and_preserves_row_colours(self):
        rows = [
            ("  Ramp → OpenAccountants", "#58a6ff"),
            ("💳 Croft Manor", "#e6edf3"),
            ("✅ Complete", "#3fb950"),
            ("⚠ Review", "#d29922"),
            ("OpenAccountants → Checked", "#39c5cf"),
            ("ℹ Review", "#39c5cf"),
            ("→ Review", "#8b949e"),
            ("Plain <text> & totals", "#c9d1d9"),
        ]
        terminal = "\n".join([rows[0][0], "", *(line for line, _ in rows[1:])]) + "\n"
        render = subprocess.CompletedProcess([], 0, stdout=terminal)
        with (
            patch("subprocess.run", return_value=render),
            patch("builtins.open", mock_open()) as write,
            redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as exit_status,
        ):
            runpy.run_path(str(ROOT / "make_svg.py"), run_name="__main__")
        self.assertEqual(exit_status.exception.code, 0)
        svg = ET.fromstring(write.return_value.write.call_args.args[0])
        text = svg.findall("{http://www.w3.org/2000/svg}text")
        self.assertEqual([(node.text, node.attrib["fill"]) for node in text], rows)
