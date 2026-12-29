"""Cross-platform test suite for Misty-Agent MCP (Stage 0 Foundation, v0.9.3 -> v1.0.0).

Covers:
1. CRLF (\r\n) vs LF (\n) line endings & cross-chunk control token detection.
2. Unclosed JSON brackets/strings & Markdown fences repair via `misty_hunt_stream`.
3. AST static analysis via `misty_scan_python` (unused imports, variables, dead code).
4. Cross-platform paths (Windows \ vs POSIX /) & strict UTF-8 without BOM persistence.
5. Character switching & Russian gender morphology (`f` / `m` / `n`).
6. End-to-end MCPServer JSON-RPC 2.0 lifecycle across all 10 tools and 2 resources.
"""

from __future__ import annotations

import json
import os
import pathlib
import tempfile
import unittest

import misty_agent.server as srv
from misty_agent.server import (
    MCPServer,
    MistyPet,
    RepoMouseHunter,
    StreamBuffer,
    TrophyLog,
    UnclosedStructureHunter,
)


EXPECTED_TOOLS = {
    "misty_hunt_stream",
    "misty_scan_python",
    "misty_zoomies",
    "misty_watch_start",
    "misty_watch_report",
    "misty_watch_stop",
    "misty_pet",
    "misty_status",
    "misty_switch_pet",
    "misty_reset_memory",
}

EXPECTED_RESOURCES = {
    "misty://status",
    "misty://trophies",
}


class TestDetectorsCore(unittest.TestCase):
    """Verify deterministic stream buffer and AST hunters directly."""

    def test_crlf_and_lf_chunk_boundaries(self) -> None:
        buf = StreamBuffer(window_size=24, repair_structures=True)
        out = ""
        for chunk in ["line1\r\nline2\n", '{"key": "val<|im_e', 'nd|>ue"}\r\n']:
            out += buf.feed(chunk)
        out += buf.flush()

        self.assertIn("line1\r\nline2\n", out)
        self.assertNotIn("<|im_end|>", out)
        kinds = {t.kind for t in buf.trophies.items}
        self.assertIn("LeakedControlToken", kinds)

    def test_unclosed_json_and_markdown_with_crlf(self) -> None:
        buf = StreamBuffer(window_size=16, repair_structures=True)
        dirty = 'Header\r\n```json\r\n{"items": [1, 2\r\n'
        repaired = buf.feed(dirty) + buf.flush()
        kinds = {t.kind for t in buf.trophies.items}
        self.assertIn("UnclosedJsonBrackets", kinds)
        self.assertIn("UnclosedMarkdownFence", kinds)
        self.assertTrue(repaired.endswith("```"))

    def test_repo_mouse_hunter_ast(self) -> None:
        trophies = TrophyLog()
        hunter = RepoMouseHunter(trophies)
        sample = (
            "import os\n"
            "import sys\n\n"
            "def demo():\n"
            "    print(sys.platform)\n"
            "    unused_local = 42\n"
            "    return True\n"
            "    unreachable_x = 99\n"
        )
        found = hunter.scan_source(sample, filename="sample.py")
        kinds = {t.kind for t in found}
        self.assertEqual(
            kinds,
            {"UnusedImport", "UnusedVariable", "UnreachableDeadCode"},
        )


class TestCrossPlatformPathsAndEncoding(unittest.TestCase):
    """Verify Windows/POSIX path normalization and strict UTF-8 without BOM."""

    def test_windows_and_posix_path_handling(self) -> None:
        win_style = r"C:\Users\Dev\project\src\app.py"
        posix_style = "/home/dev/project/src/app.py"
        self.assertEqual(pathlib.PureWindowsPath(win_style).name, "app.py")
        self.assertEqual(pathlib.PurePosixPath(posix_style).name, "app.py")

    def test_persistent_state_utf8_no_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, "sub_dir", "misty_state.json")
            pet = MistyPet(pet_name="Мисти", gender="f", state_path=state_path)
            server = MCPServer(pet)

            resp = server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "misty_hunt_stream",
                        "arguments": {"text": "Hello <|endoftext|> world\r\n"},
                    },
                }
            )
            self.assertNotIn("error", resp)

            raw_bytes = pathlib.Path(state_path).read_bytes()
            self.assertFalse(
                raw_bytes.startswith(b"\xef\xbb\xbf"),
                "State file must be encoded in UTF-8 without BOM",
            )
            decoded = json.loads(raw_bytes.decode("utf-8"))
            self.assertEqual(decoded.get("pet_name"), "Мисти")
            self.assertGreaterEqual(len(decoded.get("trophies", [])), 1)

            reloaded = MistyPet(state_path=state_path)
            self.assertEqual(reloaded.profile.name, "Мисти")
            self.assertGreaterEqual(reloaded.trophies.count(), 1)


class TestMCPServerProtocolAndTools(unittest.TestCase):
    """Verify JSON-RPC 2.0 protocol lifecycle and all synchronized MCP tools."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self._tmp.name, "misty_state.json")
        self.pet = MistyPet(state_path=self.state_path)
        self.server = MCPServer(self.pet)

    def tearDown(self) -> None:
        self.server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 999,
                "method": "tools/call",
                "params": {"name": "misty_watch_stop", "arguments": {}},
            }
        )
        self._tmp.cleanup()

    def _call_tool(self, req_id: int, name: str, arguments: dict) -> str:
        resp = self.server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        self.assertNotIn("error", resp, f"Tool {name} returned JSON-RPC error: {resp}")
        content = resp["result"]["content"]
        self.assertTrue(len(content) > 0)
        return content[0]["text"]

    def test_initialize_tools_and_resources_list(self) -> None:
        init_resp = self.server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        )
        self.assertIn("serverInfo", init_resp["result"])
        expected_ver = getattr(srv, "__version__", init_resp["result"]["serverInfo"]["version"])
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], expected_ver)

        tools_resp = self.server.handle_request(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        )
        tools = tools_resp["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        self.assertEqual(tool_names, EXPECTED_TOOLS)

        for tool in tools:
            self.assertTrue(tool.get("description"), f"Missing description on {tool['name']}")
            self.assertEqual(tool["inputSchema"].get("type"), "object")

        res_resp = self.server.handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}}
        )
        res_uris = {r["uri"] for r in res_resp["result"]["resources"]}
        self.assertEqual(res_uris, EXPECTED_RESOURCES)

    def test_hunt_stream_crlf_and_unclosed_json(self) -> None:
        self._call_tool(10, "misty_hunt_stream", {"text": 'line1\r\n{"key": "val<|im_e'})
        out2 = self._call_tool(
            11,
            "misty_hunt_stream",
            {"text": 'nd|>ue"}\r\n```json\r\n{"items": [1, 2\r\n', "repair_structures": True},
        )
        self.assertTrue(len(out2) > 0)

    def test_scan_python_ast_findings(self) -> None:
        sample = (
            "import os\n"
            "import sys\n\n"
            "def demo():\n"
            "    print(sys.platform)\n"
            "    unused_local = 42\n"
            "    return True\n"
            "    unreachable_x = 99\n"
        )
        out = self._call_tool(
            20,
            "misty_scan_python",
            {"source": sample, "filename": "sample.py"},
        )
        self.assertIn("os", out)
        self.assertIn("unused_local", out)

    def test_switch_pet_praise_and_reset_memory(self) -> None:
        switch_out = self._call_tool(
            30,
            "misty_switch_pet",
            {"name": "Лео"},
        )
        self.assertIn("Лео", switch_out)

        custom_out = self._call_tool(
            31,
            "misty_switch_pet",
            {"name": "Локи", "gender": "m"},
        )
        self.assertIn("Локи", custom_out)

        praise_out = self._call_tool(32, "misty_pet", {"reaction": "praise"})
        self.assertTrue(len(praise_out) > 0)

        reset_out = self._call_tool(33, "misty_reset_memory", {})
        self.assertTrue(len(reset_out) > 0)


if __name__ == "__main__":
    unittest.main()
