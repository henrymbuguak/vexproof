"""The Claude Code files name tools, commands and versions that exist (docs/design.md)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from vexproof import __version__
from vexproof.config import Settings
from vexproof.mcp_server.server import create_server

ROOT = Path(__file__).parents[2]
PLUGIN = ROOT / "integrations" / "claude-code"
SKILL = PLUGIN / "skills" / "triage-dependency-alerts" / "SKILL.md"
WORKFLOW = PLUGIN / "ci" / "vexproof-triage.yml"
TOOL = re.compile(r"mcp__(?:plugin_vexproof_)?vexproof__(\w+)")
SPENDS = {"scan_project", "investigate_alert"}  # each can call a paid model


def load(path: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return found


@pytest.fixture(scope="module")
def tools(tmp_path_factory: pytest.TempPathFactory) -> set[str]:
    cache = tmp_path_factory.mktemp("cache")
    server = create_server(Settings.model_validate({"VEXPROOF_CACHE_DIR": cache}))
    return {t.name for t in asyncio.run(server.list_tools())}


def test_every_tool_named_exists(tools: set[str]) -> None:
    for path in (ROOT / ".claude" / "settings.json", SKILL, WORKFLOW):
        named = set(TOOL.findall(path.read_text(encoding="utf-8")))
        assert named, path
        assert named <= tools, path


def test_nothing_that_can_spend_is_allowed_in_advance() -> None:
    allowed = " ".join(load(ROOT / ".claude" / "settings.json")["permissions"]["allow"])
    frontmatter = SKILL.read_text(encoding="utf-8").split("---")[1]
    assert not SPENDS & set(TOOL.findall(allowed))
    assert not SPENDS & set(TOOL.findall(frontmatter))
    assert "investigate_alert" not in WORKFLOW.read_text(encoding="utf-8")


def test_every_way_to_decide_a_draft_is_denied() -> None:
    denied = load(ROOT / ".claude" / "settings.json")["permissions"]["deny"]
    for decision in ("approve", "reject"):
        for rule in (
            f"Bash(vexproof {decision} *)",
            f"Bash(* vexproof {decision} *)",
            f"Bash(*/vexproof {decision} *)",
            f"Bash(*python* -m vexproof* {decision} *)",
            f"Bash(*curl *drafts/*/{decision}*)",
            f"Bash(*wget *drafts/*/{decision}*)",
        ):
            assert rule in denied


def test_the_server_never_runs_in_the_scanned_project() -> None:
    """It reads .env and the approvals from its working folder."""

    def folder(path: Path) -> str:
        server = load(path)["mcpServers"]["vexproof"]
        args: list[str] = server["args"]
        assert server["command"] == "uv"
        assert args[-2:] == ["vexproof", "mcp"]
        assert "--locked" in args
        return args[args.index("--directory") + 1]

    assert folder(PLUGIN / ".mcp.json") == "${user_config.vexproof_dir}"
    assert folder(ROOT / ".mcp.json") == "${CLAUDE_PROJECT_DIR:-.}"  # this repository's own
    manifest = load(PLUGIN / ".claude-plugin" / "plugin.json")
    assert manifest["userConfig"]["vexproof_dir"]["required"] is True


def test_the_plugin_is_listed_and_carries_vexproofs_version() -> None:
    manifest = load(PLUGIN / ".claude-plugin" / "plugin.json")
    (listed,) = load(ROOT / ".claude-plugin" / "marketplace.json")["plugins"]
    assert manifest["version"] == __version__
    assert listed["name"] == manifest["name"]
    assert (ROOT / listed["source"]).resolve() == PLUGIN
    here = ROOT / ".claude" / "skills" / "triage-dependency-alerts" / "SKILL.md"
    assert here.resolve() == SKILL  # one skill, also for whoever opens this repository


def test_the_ci_example_is_pinned_and_cannot_write() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    assert "pull_request_target" not in text
    for step in workflow["jobs"]["triage"]["steps"]:
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}$", step["uses"])
        assert "github.event" not in step.get("run", "")  # text a pull request controls
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert f"SYFT_VERSION={workflow['env']['SYFT_VERSION']}" in dockerfile
    assert workflow["env"]["SYFT_SHA256"] in dockerfile
