"""Import-direction rules: each stage may depend only on domain and earlier stages."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).parents[1] / "src" / "vexproof"
ALLOWED = {
    "domain": {"domain", "errors"},
    "ingest": {"domain", "errors", "ingest", "gitcmd"},
    "intel": {"domain", "errors", "intel"},
    # sources reads PyPI for the resolver too (ingest's Index), an earlier stage
    "sources": {"domain", "errors", "sources", "gitcmd", "intel", "ingest"},
    "static": {"domain", "errors", "static", "sources"},
    # the model layer knows nothing about vulnerabilities; symbols uses it but never the network
    "llm": {"errors", "llm"},
    "prompts": set(),
    "symbols": {"domain", "errors", "llm", "prompts", "symbols"},
    # evidence combines static analysis with the model; static never depends on it
    "evidence": {"domain", "errors", "evidence", "llm", "prompts", "static"},
    # approvals cover the facts that decide a clear; they never make one or call the model
    "approvals": {"approvals", "domain", "errors", "evidence"},
    # reports read finished findings only: they cannot change a verdict or call the model
    "report": {"domain", "errors", "report"},
    # evaluation reads findings and an observation; it reuses how clears pick their modules
    "evaluate": {"domain", "errors", "evaluate", "evidence", "symbols"},
    # MCP clients read scans through the service; approvals are out of reach (see below)
    "mcp_server": {"config", "domain", "errors", "jobs", "mcp_server", "report", "service"},
    # the web app runs scans only through the service, like the command line
    # and reads and decides VEX drafts
    "web": {
        "approvals",
        "config",
        "domain",
        "errors",
        "evaluate",
        "jobs",
        "report",
        "service",
        "symbols",
        "web",
    },
}


def test_the_mcp_server_cannot_decide_a_draft() -> None:
    """ADR 0017: it may read where a review stands, through the service, and nothing more."""
    for module in (SRC / "mcp_server").rglob("*.py"):
        source = module.read_text(encoding="utf-8")
        for call in ("ApprovalStore", "open_store", ".approve(", ".reject("):
            assert call not in source, f"{module.name} uses {call}"


def test_gitcmd_depends_only_on_errors() -> None:
    assert _vexproof_imports(SRC / "gitcmd.py") <= {"errors"}


def _vexproof_imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("vexproof."):
            found.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            found |= {a.name.split(".")[1] for a in node.names if a.name.startswith("vexproof.")}
    return found


@pytest.mark.parametrize("stage", sorted(ALLOWED))
def test_stage_imports_respect_direction(stage: str) -> None:
    stage_dir = SRC / stage
    if not stage_dir.is_dir():
        pytest.skip(f"stage {stage} not built yet")
    for module in stage_dir.rglob("*.py"):
        illegal = _vexproof_imports(module) - ALLOWED[stage]
        assert not illegal, f"{module.relative_to(SRC)} imports {sorted(illegal)}"


def test_only_the_model_layer_talks_to_the_model_api() -> None:
    for module in SRC.rglob("*.py"):
        if module.parent.name == "llm":
            continue
        source = module.read_text(encoding="utf-8")
        for sdk in ("openai", "anthropic"):
            assert f"import {sdk}" not in source, f"{module.relative_to(SRC)} imports {sdk}"


def test_prompts_are_versioned_files() -> None:
    prompts = sorted(p.name for p in (SRC / "prompts").glob("*.md"))
    assert prompts
    assert all(".v" in name for name in prompts)
