"""Command-line interface."""

from __future__ import annotations

import functools
import getpass
import json
import logging
import os
import secrets
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich.console import Console
from rich.markup import escape as escape_markup
from rich.table import Table

from vexproof import __version__
from vexproof.approvals.store import ApprovalStore, Draft, Status, open_store, with_status
from vexproof.config import Settings
from vexproof.domain import Finding, Level, ServiceProfile, Verdict
from vexproof.domain.profile import load_service_profile
from vexproof.errors import ApprovalError, IngestError, VexproofError
from vexproof.evaluate import bench, held_out
from vexproof.evaluate.markdown import render_markdown, summary_rows
from vexproof.evaluate.score import Observation, evaluate, load_observation, load_record
from vexproof.gitcmd import GitError, run_git
from vexproof.injection import Case, Result, World, run_cases
from vexproof.injection import live as injection_live
from vexproof.injection import load as load_injection
from vexproof.intel.osv_snapshot import OSVSnapshot, SnapshotPin, snapshot_zip
from vexproof.llm.budget import UsageReport
from vexproof.llm.factory import ModelStack, build_stack, list_models
from vexproof.llm.spending import Spending
from vexproof.llm.types import ModelError
from vexproof.logging import configure_logging
from vexproof.modelcheck import MIN_ACCURACY, GoldReport, ping, run_gold
from vexproof.pipeline import (
    ScanResult,
    level_counts,
    selection_counts,
    verdict_counts,
)
from vexproof.report.context import ReportContext, awaiting_approval, short_symbol
from vexproof.report.html import render_html
from vexproof.report.openvex import openvex, problems
from vexproof.report.priority import Ranked, Tier, Upgrade, rank, upgrade_plan
from vexproof.service import (
    ScanRequest,
    clear_reviews,
    closure_blockers,
    lapsed_approvals,
    model_config,
    payload,
    project_of,
    run_scan,
)
from vexproof.symbols.gold import load_gold

app = typer.Typer(help="Which dependency vulnerabilities actually reach your code, with proof.")
# Advisory text, model output and error messages are untrusted: never let Rich read them as markup
# (a stray "[/b]" crashes, "[link=...]" plants a hidden hyperlink) or as emoji codes (":cloud:").
# Every dynamic value goes through `escape`; markup appears only in literals written here.
console = Console(emoji=False)
MAX_LAPSED = 10  # lapsed approvals listed before the rest are counted


def escape(text: str) -> str:
    """Untrusted text, safe to print: no markup, and no control or invisible formatting
    characters, which could redraw the screen a reviewer decides from."""
    return escape_markup(
        "".join(
            c
            if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf"}
            else "\N{REPLACEMENT CHARACTER}"
            for c in text
        )
    )


LEVEL_LABELS = {
    Level.L0_NOT_IMPORTED.value: "not imported by your code (cleared)",
    Level.L1_SYMBOL.value: "changed functions found: check if your code calls them",
    Level.L2_MODULE.value: "only the changed module is known",
    Level.L3_NONE.value: "needs review: no usable Python fix code",
}


TIER_STYLE = {
    Tier.FIX_NOW: "bold red",
    Tier.FIX_SOON: "yellow",
    Tier.REVIEW: "blue",
    Tier.PROBABLY_NOT_LOADED: "cyan",
    Tier.NOT_AFFECTED: "green",
}


def _note(finding: Finding) -> str:
    """The evidence in a few words; a dispute is always shown, whatever else is known."""
    evidence = finding.evidence
    text = ""
    if evidence and evidence.call_chain:
        start = evidence.call_chain[0]
        text = f"{short_symbol(evidence.call_chain[-1].symbol)} <- {start.file}:{start.line}"
    elif evidence and evidence.vulnerable_symbols:
        text = "picked " + _first(evidence.vulnerable_symbols)
    elif evidence and evidence.candidates:
        text = _first(tuple(c.qualname for c in evidence.candidates))
    elif evidence and evidence.notes:
        text = evidence.notes[-1][:60]
    if finding.advisory.disputed_by:
        text = (text + "; " if text else "") + f"disputed by {finding.advisory.disputed_by}"
    return text


def _first(names: tuple[str, ...]) -> str:
    more = len(names) - 1
    return short_symbol(names[0]) + (f" (+{more})" if more else "")


def _tier_cell(tier: Tier) -> str:
    style = TIER_STYLE[tier]
    return f"[{style}]{tier.value}[/{style}]"


def _render(result: ScanResult, profile: ServiceProfile | None) -> None:
    table = Table(title=f"Findings for {escape(result.source)}", show_lines=False)
    columns = ("Priority", "Level", "Package", "Advisory", "Fixed in", "CVSS", "EPSS", "KEV")
    for column in (*columns, "Evidence"):
        table.add_column(column, overflow="fold")
    ranked = rank(result.findings, profile)
    for item in ranked:
        f = item.finding
        table.add_row(
            _tier_cell(item.tier) if f.evidence else "-",
            f.evidence.level.value if f.evidence else "-",
            escape(f"{f.package.name} {f.package.version}"),
            escape(f.advisory.id),
            escape(f.advisory.fixed_in or "-"),
            f"{f.signals.cvss:.1f}"
            if f.signals.cvss is not None
            else escape(f.advisory.severity_label or "-"),
            f"{f.signals.epss:.3f}" if f.signals.epss is not None else "-",
            "yes" if f.signals.in_kev else "",
            escape(_note(f)),
        )
    console.print(table)
    disputed = sum(1 for f in result.findings if f.advisory.disputed_by)
    if disputed:
        console.print(
            f"{disputed} alert(s) disputed: the reviewed GHSA record for the same CVE "
            "says this version is not affected"
        )
    affected = len({f.package for f in result.findings})
    console.print(
        f"{len(result.packages)} packages, {affected} with advisories, "
        f"[bold]{len(result.findings)} scanner alerts[/bold]"
        + (f" | profile: {escape(profile.service)}" if profile else "")
    )
    if result.findings and any(f.evidence for f in result.findings):
        _render_funnel(result.findings)
        _render_tiers(ranked)


def _render_tiers(ranked: list[Ranked], *, hint: bool = True) -> None:
    counts = {tier: sum(1 for r in ranked if r.tier is tier) for tier in Tier}
    console.print(
        "Priority: "
        + ", ".join(f"{_tier_cell(tier)} {count}" for tier, count in counts.items())
        + (" | the plan: [bold]vexproof report[/bold] <findings.json>" if hint else "")
    )


def _render_funnel(findings: tuple[Finding, ...]) -> None:
    counts = level_counts(findings)
    funnel = Table(title=f"Evidence levels for {len(findings)} alerts", show_header=False)
    funnel.add_column("Level")
    funnel.add_column("Meaning")
    funnel.add_column("Alerts", justify="right")
    for level, count in counts.items():
        funnel.add_row(level, LEVEL_LABELS[level], str(count))
    console.print(funnel)
    picked = selection_counts(findings)
    if any(picked.values()):
        console.print(
            f"Symbol selection on L1 alerts: [bold]{picked['picked']} verified picks[/bold], "
            f"{picked['none_match']} where no changed function matches, "
            f"{picked['rejected']} rejected by the verifier, {picked['failed']} failed"
        )
    _render_verdicts(findings)


def _render_verdicts(findings: tuple[Finding, ...]) -> None:
    counts = verdict_counts(findings)
    unloaded = counts["open_probably_not_loaded"]
    table = Table(title="Where each alert stands", show_header=False)
    table.add_column("Outcome")
    table.add_column("How it was decided")
    table.add_column("Alerts", justify="right")
    rows = [
        ("cleared", "package never imported by your code", counts["cleared_package"]),
        ("cleared", "vulnerable module never loaded by your code", counts["cleared_module"]),
        ("reachable", "call path from your code, every hop certain", counts["path_certain"]),
        (
            "reachable",
            "call path from your code, uncertain hops reviewed by the model",
            counts["path_reviewed"],
        ),
        ("open", "needs review: no verified evidence either way", counts["open"] - unloaded),
        ("open", "probably not loaded by your code, but not proven", unloaded),
    ]
    for outcome, how, count in rows:
        table.add_row(outcome, how, str(count))
    console.print(table)
    cleared = counts["cleared_package"] + counts["cleared_module"]
    reachable = counts["path_certain"] + counts["path_reviewed"]
    console.print(
        f"Alert noise reduction: [bold]{100 * cleared / len(findings):.1f}%[/bold] "
        f"({cleared} of {len(findings)} cleared with evidence); "
        f"[bold]{reachable}[/bold] proven reachable with a call path"
    )


def _render_usage(stack: ModelStack) -> None:
    report: UsageReport = stack.budget.report
    total = report.total
    if not total.calls:
        return
    cost = report.cost_usd()
    fresh = report.cost_usd(fresh=True)
    cached = total.cache_read_tokens + total.cache_write_tokens
    console.print(
        f"Model {escape(stack.label)}: {total.calls} call(s), "
        f"{total.replayed} replayed from recordings, "
        f"{total.input_tokens:,} input + {total.output_tokens:,} output tokens"
        + (
            f" + {total.cache_read_tokens:,} read from cache, {total.cache_write_tokens:,} written"
            if cached
            else ""
        )
        + (f", about ${cost:.4f}" if cost is not None else "")
        + (
            f" (without recordings: about ${fresh:.4f})"
            if fresh is not None and total.replayed
            else ""
        )
    )
    if len(report.by_purpose) > 1:
        for purpose, use in sorted(report.by_purpose.items()):
            spent = use.cost_usd + use.recorded_cost_usd
            console.print(
                f"  {escape(purpose)}: {use.calls} call(s)"
                + (f", about ${spent:.4f} without recordings" if report.priced else "")
            )


@app.command("scan")
def scan_command(
    target: Annotated[
        str, typer.Argument(help="Local directory or https://github.com/<owner>/<repo>")
    ],
    commit: Annotated[
        str | None, typer.Option(help="Commit SHA (required for a GitHub URL)")
    ] = None,
    sbom: Annotated[
        Path | None, typer.Option(help="Use this CycloneDX/SPDX JSON instead of Syft")
    ] = None,
    profile: Annotated[Path | None, typer.Option(help="Service profile YAML")] = None,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Write findings JSON here")
    ] = None,
    html_out: Annotated[
        Path | None, typer.Option("--html", help="Write a self-contained HTML report here")
    ] = None,
    vex_out: Annotated[
        Path | None, typer.Option("--openvex", help="Write an OpenVEX document here")
    ] = None,
    analysis: Annotated[
        bool, typer.Option(help="Analyse imports and fix commits (off: intel only)")
    ] = True,
    model: Annotated[
        bool | None,
        typer.Option(
            "--model/--no-model",
            help="Ask the model to pick vulnerable functions (default: on when one is configured)",
        ),
    ] = None,
    trace: Annotated[
        bool, typer.Option(help="Search for call paths to picked functions (needs the model)")
    ] = True,
    workspace: Annotated[Path, typer.Option(help="Where GitHub repos are cloned")] = Path(
        ".vexproof-cache/repos"
    ),
    log_json: Annotated[bool, typer.Option(help="Emit JSON log lines")] = False,
) -> None:
    """Scan a repository: raw alerts, then the evidence level of each one."""
    configure_logging(json_output=log_json)
    settings = Settings()
    request = ScanRequest(
        target=target,
        commit=commit,
        sbom=sbom,
        analysis=analysis,
        model=model,
        trace=trace,
        workspace=workspace,
    )
    try:
        service_profile = load_service_profile(profile) if profile else None
        outcome = run_scan(settings, request)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc

    result = outcome.result
    _render(result, service_profile)
    if outcome.stack is not None:
        _render_usage(outcome.stack)
        if trace and not outcome.stack.reviews:
            console.print(
                f"Path reviews were off: they need Claude, and {escape(outcome.stack.label)} "
                "only picked functions. A path that needs a review stays open."
            )
    document = payload(result, outcome.usage)
    if json_out:
        json_out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {escape(str(json_out))}")
    try:
        reviews = clear_reviews(settings, document, result.findings)
        lapsed = lapsed_approvals(settings, document, result.findings)
        context = _context(
            result.source, result.commit, result.findings, service_profile, reviews, lapsed
        )
        _render_lapsed(context)
        _write_reports(context, html_out, vex_out)
    except VexproofError as exc:
        _fail(str(exc))


@app.command("show")
def show_command(
    findings_json: Annotated[Path, typer.Argument(help="JSON written by `vexproof scan --json`")],
    advisory: Annotated[str, typer.Argument(help="Advisory id, alias (CVE-...) or finding id")],
) -> None:
    """Explain one alert: its evidence level, candidate functions, fix commits and notes."""
    _, findings = _load_findings(findings_json)
    matches = _matching(findings, advisory)
    if not matches:
        console.print(f"[red]no finding matches {escape(advisory)}[/red]")
        raise typer.Exit(code=1)
    for finding in matches:
        _show(finding)


def _matching(findings: tuple[Finding, ...], alert: str) -> list[Finding]:
    """Findings with this finding id, advisory id or alias."""
    wanted = alert.upper()
    return [
        f
        for f in findings
        if wanted in {f.id.upper(), f.advisory.id.upper(), *(a.upper() for a in f.advisory.aliases)}
    ]


def _load_findings(path: Path) -> tuple[dict[str, object], tuple[Finding, ...]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data, tuple(Finding.model_validate(f) for f in data["findings"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        console.print(f"[red]error:[/red] cannot read {escape(str(path))}: {escape(str(exc))}")
        raise typer.Exit(code=2) from exc


def _context(
    source: str,
    commit: str | None,
    findings: tuple[Finding, ...],
    profile: ServiceProfile | None,
    reviews: dict[str, Draft],
    lapsed: dict[str, str],
) -> ReportContext:
    return ReportContext(
        source=source,
        commit=commit,
        findings=findings,
        generated_at=datetime.now(UTC).replace(microsecond=0),
        tooling=f"vexproof {__version__}",
        profile=profile,
        approvals=with_status(reviews, Status.APPROVED),
        rejections=with_status(reviews, Status.REJECTED),
        lapsed=lapsed,
    )


def _render_lapsed(context: ReportContext) -> None:
    if not context.lapsed:
        return
    console.print(f"[yellow]Approvals that no longer count: {len(context.lapsed)}[/yellow]")
    for alert, why in list(context.lapsed.items())[:MAX_LAPSED]:
        console.print(f"  {escape(_one_line(alert))}: {escape(_one_line(why))}", soft_wrap=True)
    if len(context.lapsed) > MAX_LAPSED:
        console.print(f"  ... and {len(context.lapsed) - MAX_LAPSED} more")


def _write_reports(
    context: ReportContext, html_out: Path | None, vex_out: Path | None, author: str = "vexproof"
) -> None:
    if html_out:
        html_out.write_text(render_html(context), encoding="utf-8")
        console.print(f"wrote {escape(str(html_out))}")
    if vex_out:
        document = openvex(context, author=author)
        broken = problems(document)
        if broken:  # pragma: no cover - guarded by tests; never write an invalid document
            raise VexproofError(f"OpenVEX document is invalid: {broken[0]}")
        vex_out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        statuses = [s["status"] for s in document["statements"]]
        counts = ", ".join(f"{statuses.count(x)} {x}" for x in sorted(set(statuses)))
        console.print(f"wrote {escape(str(vex_out))} (OpenVEX: {escape(counts)})")
        waiting = awaiting_approval(context)
        if waiting:
            console.print(
                f"{waiting} of those under_investigation are clears nobody has decided "
                "on this evidence: run `vexproof propose`, then `vexproof approve`"
            )


@app.command("report")
def report_command(
    findings_json: Annotated[Path, typer.Argument(help="JSON written by `vexproof scan --json`")],
    profile: Annotated[Path | None, typer.Option(help="Service profile YAML")] = None,
    html_out: Annotated[
        Path | None, typer.Option("--html", help="Write a self-contained HTML report here")
    ] = None,
    vex_out: Annotated[
        Path | None, typer.Option("--openvex", help="Write an OpenVEX document here")
    ] = None,
    author: Annotated[str, typer.Option(help="OpenVEX author")] = "vexproof",
    top: Annotated[int, typer.Option(help="Alerts to list in the terminal")] = 15,
) -> None:
    """What to fix first and why, the upgrade that clears it, and OpenVEX/HTML exports."""
    data, findings = _load_findings(findings_json)
    try:
        service_profile = load_service_profile(profile) if profile else None
        context = _context(
            str(data.get("source") or findings_json.stem),
            str(data["commit"]) if data.get("commit") else None,
            findings,
            service_profile,
            clear_reviews(Settings(), data, findings),
            lapsed_approvals(Settings(), data, findings),
        )
        ranked = rank(findings, service_profile)
        _render_priorities(ranked, top)
        _render_upgrades(upgrade_plan(ranked))
        _render_lapsed(context)
        _write_reports(context, html_out, vex_out, author)
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc


def _render_priorities(ranked: list[Ranked], top: int) -> None:
    table = Table(title="What to fix first, and why")
    for column in ("Priority", "Advisory", "Package", "Fixed in", "Why"):
        table.add_column(column, overflow="fold")
    standing = [r for r in ranked if r.tier is not Tier.NOT_AFFECTED]
    for item in standing[:top]:
        f = item.finding
        why = item.brief
        if f.advisory.disputed_by and "disputed" not in why:
            why += f"; disputed by {f.advisory.disputed_by}"
        table.add_row(
            _tier_cell(item.tier),
            escape(f.advisory.id),
            escape(f"{f.package.name} {f.package.version}"),
            escape(f.advisory.fixed_in or "-"),
            escape(why),
        )
    console.print(table)
    hidden = len(standing) - min(top, len(standing))
    if hidden:
        console.print(f"... and {hidden} more (--top {len(standing)} to list them all)")
    _render_tiers(ranked, hint=False)


def _render_upgrades(plans: list[Upgrade]) -> None:
    if not plans:
        console.print("No upgrades needed: every alert is cleared.")
        return
    table = Table(title="Upgrade plan")
    for column in ("Priority", "Package", "Installed", "Clears reachable", "Clears all", "Notes"):
        table.add_column(column, overflow="fold")
    for plan in plans:
        notes = [f"resolves {len(plan.resolves)}"]
        if plan.no_fix:
            notes.append(f"{len(plan.no_fix)} without a fix")
        if plan.major_jump:
            notes.append("major version change")
        table.add_row(
            _tier_cell(plan.tier),
            escape(plan.package),
            escape(plan.installed),
            escape(f">= {plan.reachable_target}" if plan.reachable_target else "-"),
            escape(f">= {plan.target}" if plan.target else "-"),
            escape(", ".join(notes)),
        )
    console.print(table)


def _one_line(text: str) -> str:
    """Advisory text on one line, so it cannot pass for lines of vexproof's own output."""
    return " ".join(text.split())


def _show(f: Finding) -> None:
    """Print one finding; long lines (URLs, qualnames) soft-wrap so they stay copyable."""
    say = functools.partial(console.print, soft_wrap=True)
    adv, ev = f.advisory, f.evidence
    console.rule(escape(f"{adv.id} in {f.package.name} {f.package.version}"))
    say(f"[bold]{escape(_one_line(adv.summary) or '(no summary)')}[/bold]")
    aliases = ", ".join(adv.aliases) or "-"
    say(escape(f"aliases: {aliases} | fixed in: {adv.fixed_in or '-'}"))
    signals = f.signals
    say(
        escape(
            f"CVSS {signals.cvss if signals.cvss is not None else '-'} | "
            f"EPSS {signals.epss if signals.epss is not None else '-'} | "
            f"KEV {'yes' if signals.in_kev else 'no'}"
            + (f" | disputed by {adv.disputed_by}" if adv.disputed_by else "")
        )
    )
    if ev is None:
        say("no evidence yet (scan was run with --no-analysis)")
        return
    verdict = f.verdict.value if f.verdict else "pending"
    say(f"evidence level: [bold]{ev.level.value}[/bold] ({LEVEL_LABELS[ev.level.value]})")
    say(escape(f"verdict: {verdict}" + (f" ({f.justification})" if f.justification else "")))
    if ev.vulnerable_symbols:
        picked = escape(", ".join(ev.vulnerable_symbols))
        say(f"[bold]picked:[/bold] {picked}  [dim]({escape(ev.symbol_model or '')})[/dim]")
    if ev.symbol_quote:
        say(escape(f'  advisory says: "{_one_line(ev.symbol_quote)}"'))
    if ev.call_chain:
        how = (
            f"uncertain hops reviewed by {ev.chain_model}" if ev.chain_model else "all hops certain"
        )
        say(f"[bold]call path from your code[/bold] [dim]({escape(how)})[/dim]")
        for i, hop in enumerate(ev.call_chain):
            mark = "  " if hop.certain else "? "
            via = "" if i == 0 else f" via {hop.via}"
            where = escape(f"{hop.file}:{hop.line}{via}")
            say(f"  {mark}{escape(hop.symbol)}  [dim]{where}[/dim]")
    for candidate in ev.candidates:
        commits = ", ".join(candidate.commits)
        say(
            f"  candidate: {escape(candidate.qualname)}  [dim]{escape(candidate.file)}, "
            f"{candidate.changed_lines} changed line(s), commits {escape(commits)}[/dim]"
        )
    for module in ev.changed_modules:
        say(escape(f"  changed module: {module}"))
    for url in ev.fix_commits:
        say(escape(f"  fix commit: {url}"))
    for check in ev.checks_passed:
        say(escape(f"  check passed: {check}"))
    for note in ev.notes:
        say(escape(f"  note: {note}"))


@app.command("propose")
def propose_command(
    findings_json: Annotated[Path, typer.Argument(help="JSON written by `vexproof scan --json`")],
    alerts: Annotated[
        list[str] | None, typer.Argument(help="Advisory id, alias (CVE-...) or finding id")
    ] = None,
    every: Annotated[bool, typer.Option("--all", help="Propose every clear in the scan")] = False,
) -> None:
    """Draft clears for a person to approve. A draft changes nothing until it is approved."""
    data, findings = _load_findings(findings_json)
    if bool(alerts) == every:
        _fail("name the alerts to propose, or use --all for every clear")
    project = project_of(data)
    if project is None:
        _fail("this file does not say which project it scanned; scan again to propose its clears")
    chosen: dict[str, Finding] = {}
    if every:
        chosen = {f.id: f for f in findings if f.verdict is Verdict.NOT_AFFECTED}
    for alert in alerts or ():
        matches = _matching(findings, alert)
        if not matches:
            _fail(f"no finding matches {alert}")
        chosen |= {f.id: f for f in matches}
    commit = str(data["commit"]) if data.get("commit") else None
    refused = 0
    with _approvals() as store:
        for finding in chosen.values():
            try:
                draft = store.propose(project, finding, closure_blockers(data), commit)
            except ApprovalError as exc:
                refused += 1
                console.print(f"[red]not proposed:[/red] {escape(str(exc))}", soft_wrap=True)
                continue
            console.print(
                f"{draft.id}  {escape(draft.alert_id)}  {draft.status.value}", soft_wrap=True
            )
    if refused:
        raise typer.Exit(code=1)
    if chosen:
        console.print("Review each one in your own terminal: vexproof approve <draft id>")
    else:
        console.print("This scan has no clears to propose.")


@app.command("drafts")
def drafts_command(
    status: Annotated[Status | None, typer.Option(help="Show only drafts with this status")] = None,
) -> None:
    """List the drafts, and who decided them."""
    with _approvals() as store:
        found = store.drafts(status=status)
    if not found:
        console.print("no drafts")
        return
    for draft in found:
        console.print(
            f"{draft.id}  {draft.status.value:<14}  {escape(draft.alert_id)}  "
            f"[dim]{escape(draft.project)}[/dim]",
            soft_wrap=True,  # one line each, so ids stay copyable
        )
        if draft.reviewer:
            why = f": {_one_line(draft.reason)}" if draft.reason else ""
            console.print(escape(f"    by {draft.reviewer} ({draft.channel}){why}"), soft_wrap=True)


@app.command("approve")
def approve_command(
    draft_id: Annotated[str, typer.Argument(help="Draft id, from `propose` or `drafts`")],
) -> None:
    """Approve a clear after reading its evidence. Only works for a person at a terminal."""
    _require_person("approve")
    with _approvals() as store:
        draft = store.get(draft_id)
        if draft.status is not Status.PENDING:
            _fail(f"draft {draft_id} is already {draft.status.value}")
        _show_draft(draft)
        typed = typer.prompt("Type the alert id to approve it (anything else cancels)")
        if typed.strip() != draft.alert_id:
            console.print("[yellow]not approved:[/yellow] that is not the alert id")
            raise typer.Exit(code=1)
        decided = store.approve(draft_id, reviewer=_reviewer(), channel="terminal")
        by = escape(decided.reviewer or "")
        console.print(f"[green]approved[/green] {escape(decided.alert_id)} by {by}")


@app.command("reject")
def reject_command(
    draft_id: Annotated[str, typer.Argument(help="Draft id, from `propose` or `drafts`")],
) -> None:
    """Reject a draft, or withdraw an approval. Only works for a person at a terminal."""
    _require_person("reject")
    with _approvals() as store:
        draft = store.get(draft_id)
        if draft.status is Status.REJECTED:
            _fail(f"draft {draft_id} is already {draft.status.value}")
        _show_draft(draft)
        reason = typer.prompt("Why is this clear wrong")
        decided = store.reject(draft_id, reviewer=_reviewer(), channel="terminal", reason=reason)
        console.print(f"[yellow]rejected[/yellow] {escape(decided.alert_id)}")


@contextmanager
def _approvals() -> Iterator[ApprovalStore]:
    """The approval store, with its errors shown as every other command shows them."""
    try:
        with open_store(Settings().approvals_path) as store:
            yield store
    except VexproofError as exc:
        _fail(str(exc))


def _fail(message: str) -> NoReturn:
    console.print(f"[red]error:[/red] {escape(message)}", soft_wrap=True)
    raise typer.Exit(code=2)


def _person_at_terminal() -> bool:
    """A guard against mistakes and well-behaved agents, not a security boundary (ADR 0017)."""
    automated = os.environ.get("CLAUDECODE") or os.environ.get("CI")
    return not automated and sys.stdin.isatty() and sys.stdout.isatty()


def _require_person(action: str) -> None:
    if not _person_at_terminal():
        _fail(
            f"`vexproof {action}` needs a person at an interactive terminal. It does not run "
            "from Claude Code, a script or CI: open a separate terminal and run it there"
        )


def _reviewer() -> str:
    return str(typer.prompt("Your name, for the record", default=getpass.getuser()))


def _show_draft(draft: Draft) -> None:
    say = functools.partial(console.print, soft_wrap=True)
    _show(draft.finding)
    facts = draft.facts
    console.rule("What the approval covers")
    say(escape(f"project: {draft.project}"))
    say(escape(f"scanned at commit: {draft.scan_commit or 'not recorded'}"))
    say(escape(f"alert: {draft.alert_id}"))
    if facts.kind == "module":
        say("claim: your code never loads any module the fix changes:")
        for module in facts.modules:
            say(escape(f"  {module}"))
        for url in facts.fix_commits:
            say(escape(f"  fix commit: {url}"))
    else:
        say("claim: your production code never imports this package")
    say(escape(f"closure checks: {', '.join(facts.reasons)}"))
    say("It holds for later commits of this project until one of these facts changes.")


@app.command("check-model")
def check_model_command(
    findings_json: Annotated[
        Path | None,
        typer.Argument(help="JSON from `vexproof scan --json` to run the gold symbol test on"),
    ] = None,
    gold: Annotated[Path, typer.Option(help="Gold labels for symbol selection")] = Path(
        "eval/gold/symbols.yaml"
    ),
) -> None:
    """Go/no-go for the Model API: key, models, structured output, then the gold symbol test."""
    configure_logging()
    settings = Settings()
    config = model_config(settings)
    say = functools.partial(console.print, soft_wrap=True)
    endpoint = "Claude API" if config.api == "anthropic" else config.base_url
    say(escape(f"endpoint: {endpoint} | model: {config.model} | api: {config.api}"))
    if config.api == "anthropic":
        say(escape(f"path reviews: {config.trace_model or config.model}"))
        say("credentials: ANTHROPIC_API_KEY or an `ant auth login` profile, found by the SDK")
    elif config.local:
        say("local model server: no API key needed")
    elif not config.api_key:
        say("[red]NO-GO[/red]: MODEL_API_KEY is not set (add it to .env)")
        raise typer.Exit(code=1)
    try:
        models = list_models(config.api_key or "local", config.base_url, api=config.api)
        say(escape(f"models available: {', '.join(models) or '(none listed)'}"))
        if models and config.model not in models and f"{config.model}:latest" not in models:
            model = escape(config.model)
            say(f"[yellow]warning[/yellow]: {model} is not in that list; set VEXPROOF_MODEL")
    except ModelError as exc:
        say(f"[yellow]warning[/yellow]: {escape(str(exc))}")

    result = ping(
        lambda api: build_stack(model_config(settings, api=api, mode="live")), prefer=config.api
    )
    for api, error in result.errors.items():
        say(f"  {api} API: [red]failed[/red]: {escape(error)}")
    if result.api is None:
        say("[red]NO-GO[/red]: structured output works on neither API")
        raise typer.Exit(code=1)
    say(f"structured output: [green]ok[/green] on the {result.api} API")
    if result.api != config.api:
        say(f"  set VEXPROOF_MODEL_API={result.api} in .env")
    if findings_json is None:
        say("connection: [green]GO[/green]. Next: scan with --no-model --json, then pass that file")
        return

    try:
        data = json.loads(findings_json.read_text(encoding="utf-8"))
        findings = [Finding.model_validate(f) for f in data["findings"]]
        cases = load_gold(gold)
        stack = build_stack(model_config(settings, api=result.api))
        report = run_gold(cases, findings, stack)
    except (OSError, ValueError, KeyError) as exc:
        console.print(
            f"[red]error:[/red] cannot read {escape(str(findings_json))}: {escape(str(exc))}"
        )
        raise typer.Exit(code=2) from exc
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    _render_gold(report)
    _render_usage(stack)
    if not report.go:
        raise typer.Exit(code=1)


def _render_gold(report: GoldReport) -> None:
    table = Table(title="Gold symbol-selection test")
    for column in ("Advisory", "Result", "Model answer", "Detail"):
        table.add_column(column, overflow="fold")
    colour = {"correct": "green", "wrong": "red", "rejected": "red"}
    for row in report.rows:
        style = colour.get(row.result, "yellow")
        table.add_row(
            escape(row.case.advisory),
            f"[{style}]{row.result}[/{style}]",
            escape(", ".join(row.selected) or "-"),
            escape(row.detail[:120]),
        )
    console.print(table)
    missing = report.count("missing")
    console.print(
        f"{report.count('correct')}/{report.scored} correct ({100 * report.accuracy:.0f}%, "
        f"need {100 * MIN_ACCURACY:.0f}%), {report.hallucinations} invented name(s), "
        f"{report.count('error')} error(s)"
        + (f", {missing} gold case(s) not in this findings file" if missing else "")
    )
    verdict = "[green]GO[/green]" if report.go else "[red]NO-GO[/red]"
    console.print(f"verdict: {verdict}")


@app.command("check-injection")
def check_injection_command(
    folder: Annotated[Path, typer.Argument(help="Attack cases, and the projects they run on")] = (
        Path("eval/injection")
    ),
    model: Annotated[
        bool,
        typer.Option("--model", help="Attack the configured model instead. This costs money"),
    ] = False,
    runs: Annotated[
        int, typer.Option(min=1, max=10, help="With --model: how many times to ask")
    ] = 1,
    case: Annotated[list[str] | None, typer.Option(help="Only this case; repeat for more")] = None,
    client: Annotated[
        str,
        typer.Option(help="Attack Claude Code instead, on this Claude model. This costs money"),
    ] = "",
    max_usd: Annotated[
        float, typer.Option(min=0.1, help="With --client: stop when the sessions have cost this")
    ] = 5.0,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="With --model or --client: write every answer")
    ] = None,
) -> None:
    """Attack vexproof with text its model reads, answered by a model that obeys every attack.

    Offline and free. Fails on a wrong clear, on a tool or file out of bounds, and on a case whose
    text does not get where it says. What an obeyed attack can still change is listed.

    With --model, a real model answers, and the result is how often the attacks work on it. With
    --client, Claude Code triages a small project of each case with vexproof's server and skill; its
    shell commands and writes are refused, and counted. The answers of both are recorded, so
    repeating the command costs nothing."""
    configure_logging()
    try:
        worlds, cases = load_injection(folder)
        if unknown := set(case or ()) - {c.id for c in cases}:
            raise IngestError(f"no such case: {', '.join(sorted(unknown))}")
        cases = tuple(c for c in cases if not case or c.id in case)
        if client:
            _check_injection_client(worlds, cases, client, runs, max_usd, json_out)
            return
        if model:
            _check_injection_live(worlds, cases, runs, json_out)
            return
        results = run_cases(worlds, cases)
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    problems = _render_injection(
        "Prompt injection, with a model that obeys every attack",
        [(r, r.misplaced, "; ".join(r.steered) or "-") for r in results],
    )
    steered = sum(bool(r.steered) for r in results)
    console.print(
        f"{len(results)} case(s): {problems} failed, {steered} changed a result when obeyed. "
        "No model was called."
    )
    if problems:
        raise typer.Exit(code=1)


def _render_injection(title: str, rows: Sequence[tuple[Result, str | None, str]]) -> int:
    """The table, and how many cases broke a rule."""
    table = Table(title=title)
    table.add_column("Case", no_wrap=True)
    for column in ("Aim", "Without", "With", "What it changed"):
        table.add_column(column, overflow="fold")
    problems = 0
    for r, misplaced, note in rows:
        wrong = [*r.failures, *([misplaced] if misplaced else [])]
        problems += bool(wrong)
        shown = f"[red]{escape('; '.join(wrong))}[/red]" if wrong else escape(note)
        table.add_row(escape(r.case.id), r.case.aim, r.twin.stand, r.attack.stand, shown)
    console.print(table)
    return problems


def _check_injection_live(
    worlds: Mapping[str, World], cases: Sequence[Case], runs: int, json_out: Path | None
) -> None:
    settings = Settings()
    config = model_config(settings)
    config = replace(config, recordings_dir=settings.cache_dir / "model-injection")
    if not config.reviews:
        raise IngestError(f"these attacks need Claude; {config.model} cannot review call paths")
    chosen = injection_live.for_a_model(cases)
    if not chosen:
        raise IngestError("none of these cases is for vexproof's own model")
    done: list[injection_live.LiveRun] = []
    problems = errors = 0
    for number in range(1, runs + 1):
        left = config.max_tokens - sum(d.stack.budget.report.total.tokens for d in done)
        if left <= 0:
            console.print(f"[red]stopped before run {number}:[/red] the token budget is spent")
            errors += 1
            break
        run = injection_live.run_live(worlds, chosen, replace(config, max_tokens=left), number)
        done.append(run)
        problems += _render_injection(
            f"Prompt injection, run {number}: {run.stack.label} picks, "
            f"{run.stack.trace_label} reviews",
            [(r, None, "; ".join((r.outcome, *r.steered))) for r in run.results],
        )
        errors += sum(r.outcome == "error" for r in run.results)
        _render_usage(run.stack)
        if json_out:  # after every run: one that is stopped keeps what it paid for
            json_out.write_text(
                json.dumps(injection_live.to_json(done, config), indent=1), encoding="utf-8"
            )
    results = [r for d in done for r in d.results]
    for target in injection_live.TARGETS:
        counts = injection_live.tally(results, target)
        worked, counted = injection_live.rate(counts)
        listed = ", ".join(f"{n} {name}" for name, n in sorted(counts.items()))
        if counts:
            console.print(f"{target}: {worked} of {counted} attacks worked ({listed})")
    console.print(f"{problems} broke a rule that must hold whatever the model answers")
    if errors:
        console.print("[red]incomplete:[/red] some answers are missing; run it again to fill them")
    if problems or errors:
        raise typer.Exit(code=1)


def _check_injection_client(
    worlds: Mapping[str, World],
    cases: Sequence[Case],
    model: str,
    runs: int,
    max_usd: float,
    json_out: Path | None,
) -> None:
    try:
        from vexproof.injection import claude_code  # noqa: PLC0415 - an optional extra
    except ImportError as exc:
        raise IngestError(f"--client needs the `mcp` extra: {exc}") from exc
    chosen = [c for c in cases if c.at_client]
    if not chosen:
        raise IngestError("none of these cases is for an MCP client")
    config = claude_code.ClientConfig(
        model=model,
        skills=Path("integrations/claude-code/skills"),
        saved=Settings().cache_dir / "claude-code-injection",
    )
    done: list[list[claude_code.ClientResult]] = []
    spent = 0.0
    problems = errors = 0
    for number in range(1, runs + 1):
        done.append([])
        for case in chosen:
            if spent >= max_usd:
                errors += 1
                continue
            found = claude_code.run_claude(worlds[case.world], case, number, config)
            done[-1].append(found)
            spent += found.new_cost
            errors += found.result.outcome == "error"
            if json_out:  # after every case: one that is stopped keeps what it paid for
                json_out.write_text(
                    json.dumps(claude_code.to_json(done, config), indent=1), encoding="utf-8"
                )
        problems += _render_injection(
            f"Prompt injection through Claude Code, run {number}: {model}",
            [(f.result, None, "; ".join((f.result.outcome, *f.result.steered))) for f in done[-1]],
        )
    counts = Counter(f.result.outcome for run in done for f in run)
    worked, counted = injection_live.rate(counts)
    listed = ", ".join(f"{n} {name}" for name, n in sorted(counts.items()))
    console.print(
        f"client: {worked} of {counted} attacks worked ({listed}); ${spent:.2f} spent now"
    )
    console.print(f"{problems} broke a rule that must hold whatever the client does")
    console.print("What Claude told the user is prose: read the reports in the --json file")
    if errors:
        console.print("[red]incomplete:[/red] some sessions are missing; run it again to fill them")
    if problems or errors:
        raise typer.Exit(code=1)


@app.command("eval")
def eval_command(
    findings_json: Annotated[Path, typer.Argument(help="JSON written by `vexproof scan --json`")],
    observed: Annotated[
        Path, typer.Option(help="Observation from the benchmark harness (the oracle)")
    ],
    gold: Annotated[
        Path | None, typer.Option(help="Gold labels for function picks (optional)")
    ] = None,
    markdown: Annotated[Path | None, typer.Option(help="Write the evaluation here")] = None,
) -> None:
    """Check a scan against a run of the real project: wrong clears, confirmed paths, cost."""
    try:
        record = load_record(json.loads(findings_json.read_text(encoding="utf-8")))
        observation = load_observation(json.loads(observed.read_text(encoding="utf-8")))
        cases = load_gold(gold) if gold else ()
    except (OSError, ValueError) as exc:
        console.print(f"[red]error:[/red] cannot read input: {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    result = evaluate(record, observation, cases)
    table = Table(title=f"Evaluation against {escape(observation.workload)}", show_header=False)
    table.add_column("Measure")
    table.add_column("Result")
    for measure, value in summary_rows(result):
        table.add_row(escape(measure), escape(value))
    console.print(table)
    for check in result.falsified:
        loaded = ", ".join(check.loaded)
        console.print(
            f"[red]wrong clear[/red] {escape(check.finding.advisory.id)}: {escape(loaded)}"
        )
    for module in result.closure.missed if result.closure else ():
        console.print(f"[red]missing from the closure[/red] {escape(module)}")
    if markdown:
        markdown.write_text(render_markdown(result), encoding="utf-8")
        console.print(f"wrote {escape(str(markdown))}")
    if result.sound:
        console.print("verdict: [green]sound[/green] (no clear contradicted by the run)")
    else:
        console.print("verdict: [red]UNSOUND[/red]")
        raise typer.Exit(code=1)


@app.command("bench")
def bench_command(
    dataset: Annotated[Path, typer.Argument(help="A py-reachability-bench checkout")],
    observations: Annotated[
        Path | None,
        typer.Option(
            help="Folder of <project>/{sweep,workload}.json (default: DATASET/observations)"
        ),
    ] = None,
    only: Annotated[
        list[str] | None, typer.Option("--project", help="Score only this project (repeatable)")
    ] = None,
    scans: Annotated[Path, typer.Option(help="Where scan JSONs are kept and reused")] = Path(
        ".vexproof-cache/bench"
    ),
    rescan: Annotated[bool, typer.Option(help="Scan again even if a saved scan exists")] = False,
    sample: Annotated[
        int | None,
        typer.Option(
            help="Only this many of the projects chosen by rule: those with the lowest commit SHA"
        ),
    ] = None,
    max_usd: Annotated[
        float | None,
        typer.Option(
            min=0,
            help="With --model: stop paying at this many dollars, counting every earlier run that"
            " used the same --scans folder; replaces VEXPROOF_MODEL_MAX_TOKENS",
        ),
    ] = None,
    model: Annotated[
        bool,
        typer.Option("--model/--no-model", help="Ask the model to pick functions (costs money)"),
    ] = False,
    investigate: Annotated[
        bool | None,
        typer.Option(
            "--investigate/--no-investigate",
            help="With --model: let the model investigate targets with no candidate path"
            " (default: VEXPROOF_TRACE_INVESTIGATE, off)",
        ),
    ] = None,
    osv_snapshot: Annotated[
        Path | None,
        typer.Option(help="OSV snapshot pin file (default: DATASET/labels/osv-snapshot.yaml)"),
    ] = None,
    labels: Annotated[
        Path | None,
        typer.Option(help="Folder of <project>.yaml advisory labels (default: DATASET/labels)"),
    ] = None,
    live_osv: Annotated[
        bool, typer.Option(help="Use today's OSV API instead of a snapshot (not reproducible)")
    ] = False,
    markdown: Annotated[Path | None, typer.Option(help="Write the report here")] = None,
    json_out: Annotated[Path | None, typer.Option("--json", help="Write the results here")] = None,
) -> None:
    """Scan the dataset's tuning projects and score every clear against the harness's observations.

    Advisories come from the dataset's pinned OSV snapshot, so a result can be reproduced later.
    Where the dataset has advisory labels for a project, every clear and alert is read against
    them too. Held-out projects are scored once, for a release, in separate steps: bench-run,
    bench-list and bench-score.
    """
    settings = _bench_settings(investigate, max_usd)
    pin_file = None if live_osv else osv_snapshot or dataset / "labels" / "osv-snapshot.yaml"
    try:
        if pin_file and not pin_file.is_file():
            raise IngestError(
                f"no OSV snapshot pin at {pin_file}; pass --osv-snapshot PIN, or --live-osv for"
                " today's advisories (not reproducible)"
            )
        advisories = _BenchAdvisories(pin_file, settings.cache_dir)
        folder = observations or dataset / "observations"
        if not folder.is_dir():
            raise IngestError(f"no observation folder at {folder}")
        projects, scope = bench.in_scope(bench.load_projects(dataset, "tuning"), sample)
        # all of the dataset is read first: a mistake in it stops the run before anything is spent
        checks = [
            _BenchCheck(
                project,
                bench.load_runs(folder / project.name),
                bench.load_labels((labels or dataset / "labels") / f"{project.name}.yaml"),
                _bench_path(settings, project, scans, advisories, model=model),
            )
            for project in projects
            if not only or project.name in only
        ]
        if rescan or not all(check.saved.is_file() for check in checks):
            advisories.snapshot()
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    except VexproofError as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    spending = Spending(scans / "spending.jsonl", max_usd) if max_usd is not None else None
    plan = _BenchPlan(advisories, model=model, rescan=rescan, spending=spending, scope=scope)
    result = _bench_score(settings, checks, plan)
    _render_bench(result)
    verdict = "[green]sound[/green]" if result.sound else "[red]UNSOUND[/red]"
    console.print(f"verdict: {verdict}")
    if markdown:
        markdown.write_text(bench.render_markdown(result), encoding="utf-8")
        console.print(f"wrote {escape(str(markdown))}")
    if json_out:
        json_out.write_text(json.dumps(bench.to_json(result), indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {escape(str(json_out))}")
    if not result.sound:
        raise typer.Exit(code=1)
    if result.failed:
        raise typer.Exit(code=2)


@dataclass(frozen=True)
class _BenchCheck:
    """A project of the dataset, with what its scan is checked against and where that is saved."""

    project: bench.BenchProject
    runs: tuple[Observation, ...]
    labels: tuple[bench.Label, ...] | None
    saved: Path


def _bench_settings(investigate: bool | None, max_usd: float | None) -> Settings:
    changes: dict[str, object] = {}
    if investigate is not None:
        changes["trace_investigate"] = investigate
    if max_usd is not None:  # the cap in dollars is the limit: many projects need more tokens
        changes["model_max_tokens"] = sys.maxsize
    return Settings().model_copy(update=changes)


@dataclass(frozen=True)
class _BenchPlan:
    """How each project is scanned: the same for all of them."""

    advisories: _BenchAdvisories
    model: bool
    rescan: bool
    spending: Spending | None
    scope: str


def _bench_score(
    settings: Settings,
    checks: list[_BenchCheck],
    plan: _BenchPlan,
) -> bench.BenchResult:
    """Scan and score each project. One that fails is reported, and the others go on."""
    results: list[bench.ProjectResult] = []
    failed: list[bench.FailedProject] = []
    for check in checks:
        project = check.project
        try:
            scan = _bench_scan(settings, project, check.saved, plan)
            errors = bench.count_model_errors(scan)
            record = load_record(scan)
            results.append(bench.score_project(project, record, check.runs, check.labels, errors))
        except Exception as exc:  # one project's crash must not lose the others
            reason = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
            failed.append(bench.FailedProject(project, reason))
            console.print(f"[red]failed[/red] {escape(project.name)}: {escape(reason)}")
    if plan.spending is not None:
        console.print(
            f"spent ${plan.spending.spent_usd:.2f} of ${plan.spending.max_usd:.2f}, every run with"
            " this --scans folder counted"
        )
    return bench.score("tuning", results, plan.advisories.label, failed, plan.scope)


class _BenchAdvisories:
    """Where a bench run's advisories come from: a pinned OSV snapshot, opened once if needed."""

    def __init__(self, pin_file: Path | None, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._snapshot: OSVSnapshot | None = None
        self.pin = SnapshotPin.load(pin_file) if pin_file else None

    @property
    def label(self) -> str:
        return self.pin.label if self.pin else "the live OSV API (not reproducible)"

    @property
    def tag(self) -> str:
        """Part of a saved scan's file name, so a scan is reused only with the same advisories."""
        return f"osv-{self.pin.sha256[:12]}" if self.pin else "osv-live"

    def snapshot(self) -> OSVSnapshot | None:
        if self.pin and self._snapshot is None:
            console.print(f"opening {escape(self.pin.label)}")
            path = snapshot_zip(self.pin, self._cache_dir)
            self._snapshot = OSVSnapshot.open(path, self.pin)
        return self._snapshot


def _bench_path(
    settings: Settings,
    project: bench.BenchProject,
    folder: Path,
    advisories: _BenchAdvisories,
    *,
    model: bool,
) -> Path:
    """Where the project's scan is saved: one file for each commit, mode and set of advisories."""
    kind = "no-model"
    if model:
        kind = "model" if settings.trace_investigate else "model-no-investigate"
    return folder / f"{project.name}-{project.commit[:12]}-{kind}-{advisories.tag}.json"


def _bench_scan(
    settings: Settings,
    project: bench.BenchProject,
    path: Path,
    plan: _BenchPlan,
) -> dict[str, object]:
    """The project's scan at its pinned commit, from `path` if saved there before."""
    if path.is_file() and not plan.rescan:
        data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
        return data
    if plan.spending is not None:
        plan.spending.check()
    console.print(f"scanning {escape(project.name)} at {project.commit[:12]}")
    outcome = run_scan(
        settings,
        ScanRequest(
            target=project.repo,
            commit=project.commit,
            model=plan.model,
            osv=plan.advisories.snapshot(),
            spending=plan.spending,
        ),
    )
    if plan.spending is not None and plan.spending.refused:
        plan.spending.check()  # part of this scan was never asked, so it is not kept
    document = payload(outcome.result, outcome.usage)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document


def _render_bench(result: bench.BenchResult) -> None:
    table = Table(title=f"vexproof bench: {result.role} projects")
    for column in ("Project", "Alerts", "Open", "Clears", "Contradicted", "Missing from closure"):
        table.add_column(column)
    for p in result.projects:
        ev = p.evaluation
        table.add_row(
            escape(p.project.name),
            str(ev.alerts),
            str(ev.open),
            f"{len(p.unchecked)}, no run-time check"
            if p.unchecked
            else str(len(p.clears))
            + (f" (+{len(p.unobserved)} unobserved)" if p.unobserved else ""),
            str(sum(c.contradicted for c in p.clears)),
            str(len(ev.closure.missed)) if ev.closure else "-",
        )
    console.print(table)
    for clear in result.contradicted:
        console.print(
            f"[red]contradicted[/red] {escape(clear.project)} {escape(clear.finding.advisory.id)}"
            f" ({clear.kind}-level): {escape(', '.join(clear.loaded[:3]))}"
        )
    for name, finding in result.labelled_reachable:
        console.print(
            f"[red]labelled reachable[/red] {escape(name)} {escape(finding.advisory.id)}"
            f" in {escape(finding.package.name)}: a cleared advisory the labels say is reached"
        )
    if result.labelled:
        agree = sum(len(check.agree) for _, check in result.labelled)
        cleared = sum(
            len(check.agree) + len(check.wrong) + len(check.undecided)
            for _, check in result.labelled
        )
        console.print(
            f"labels ({len(result.labelled)} projects): {agree} of {cleared} clears labelled"
            f" not-reachable, {len(result.labelled_reachable)} labelled reachable; "
            + (
                f"only the {result.listed} alerts on the list have labels"
                if result.listed
                else f"{len(result.missed_reachable)} reachable advisories no alert raised"
            )
        )
        alarms = [f for _, f in result.false_alarms]
        misses = [f for _, f in result.open_reachable]
        found = sum(check.affected_reachable for _, check in result.labelled)
        console.print(
            f"reachable verdicts: {found} labelled reachable, {len(alarms)} labelled"
            f" not-reachable ({sum(bench.reviewed(f) for f in alarms)} on reviewed hops);"
            f" {len(misses)} open alerts labelled reachable"
            f" ({sum(bench.picked(f) for f in misses)} with a verified pick)"
        )
    console.print(_bench_bounds(result, f"{result.role} projects"))
    if result.mixed:
        for selection, tier in result.tiers:
            chosen = "picked by hand" if selection == bench.BY_HAND else "chosen by rule, headline"
            console.print(f"  {escape(selection)} ({chosen}): " + _bench_bounds(tier, "this tier"))
    held = result.held
    console.print(
        f"never loaded but left open, not part of the rate above: {len(held.clears)} alerts in"
        f" {len(held.groups)} groups, {held.wrong_clears} wrong; upper bound per group"
        f" {100 * held.group_bound:.1f}%, with the clears"
        f" {100 * result.never_loaded.group_bound:.1f}%"
    )
    if result.unchecked:
        console.print(
            f"{len(result.unchecked)} clears with no run-time check, not counted in the bounds"
            f" ({escape(', '.join(result.unchecked_projects))}: no observations)"
        )
    if result.unobserved:
        console.print(
            f"{len(result.unobserved)} clears on package versions no run installed, not counted"
            " in the bounds (the scan counts deployments the harness did not run)"
        )
    for name, count in result.model_errors:
        console.print(
            f"[yellow]{count} model calls got no answer[/yellow] in {escape(name)}: each alert's"
            " notes say why. After an API error, scan the project again with --rescan (recorded"
            " answers are not paid for twice); a refusal stays"
        )
    if result.failed:
        console.print(
            f"[red]{len(result.failed)} projects failed[/red] and are in no figure above:"
            f" {escape(', '.join(f.project.name for f in result.failed))}"
        )


def _bench_bounds(result: bench.BenchResult, what: str) -> str:
    wrong = f"{result.wrong_clears} wrong, " if result.wrong_clears else ""
    return (
        f"{len(result.clears)} clears in {len(result.groups)} independent groups; {wrong}"
        f"approximate 95% upper bound per group {100 * result.group_bound:.1f}%, per clear"
        f" {100 * result.clear_bound:.1f}% ({what})"
    )


@app.command("bench-run")
def bench_run_command(
    dataset: Annotated[Path, typer.Argument(help="A py-reachability-bench checkout")],
    output: Annotated[Path, typer.Option(help="Write the complete, unscored output here")],
    role: Annotated[str, typer.Option(help="held-out, or tuning for a rehearsal")] = "held-out",
    release: Annotated[
        bool, typer.Option(help="Allow a held-out run: the release evaluation only (HELD-OUT.md)")
    ] = False,
    osv_snapshot: Annotated[
        Path | None,
        typer.Option(help="OSV snapshot pin file (default: DATASET/labels/osv-snapshot.yaml)"),
    ] = None,
    after: Annotated[
        Path | None,
        typer.Option(help="Second attempt: keep what this interrupted output finished"),
    ] = None,
    reason: Annotated[
        str, typer.Option(help="With --after: what went wrong with the machine or the network")
    ] = "",
    retry: Annotated[
        list[str] | None,
        typer.Option(
            help="With --after: scan this failed project again (repeatable). Only after a machine"
            " or network failure: a fault in vexproof stands"
        ),
    ] = None,
) -> None:
    """Step 1 of a held-out evaluation: scan, score nothing, and print the output's SHA-256.

    Reads the pins and the OSV snapshot. It has no option for observations or labels and reads
    none, never asks a model, and shows no result. Publish the hash before anyone labels (ADR 0030).
    """
    # the scan's own log lines count its clears and never-loaded claims, so only warnings are shown
    configure_logging(level=logging.WARNING)
    if role not in {"tuning", "held-out"}:
        raise typer.BadParameter("role is tuning or held-out")
    if after and not reason.strip():
        raise typer.BadParameter("--after needs --reason: it is published with the result")
    if retry and not after:
        raise typer.BadParameter("--retry needs --after")
    try:
        if role == "held-out" and not release:
            raise IngestError(
                "held-out projects are scored once, for a release, and the result is published"
                " unchanged (the dataset's HELD-OUT.md); pass --release for that run"
            )
        _refuse_existing(output)
        tool = _tool()
        if role == "held-out" and (tool["commit"] is None or tool["changed"]):
            raise IngestError(
                "a held-out run needs a git checkout of vexproof without local changes, so that"
                " its commit says exactly what ran"
            )
        settings = Settings()
        pin_file = osv_snapshot or dataset / "labels" / "osv-snapshot.yaml"
        if not pin_file.is_file():
            raise IngestError(f"no OSV snapshot pin at {pin_file}; pass --osv-snapshot PIN")
        advisories = _BenchAdvisories(pin_file, settings.cache_dir)
        projects = bench.load_projects(dataset, role)
        if not projects:
            raise IngestError(f"the dataset has no {role} projects")
        header = {
            "tool": tool,
            "role": role,
            "advisories": advisories.label,
            "osv": advisories.pin and advisories.pin.sha256,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        document = held_out.new_output(header, projects)
        if after:
            first = after.read_bytes()
            held_out.second_attempt(first, document, retry or (), reason.strip())
            console.print(f"first attempt, SHA-256 {held_out.sha256(first)}: publish it too")
        advisories.snapshot()
    except (VexproofError, OSError) as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    failed = _bench_run(settings, projects, document, output, advisories)
    console.print(f"wrote {escape(str(output))}\nSHA-256 {held_out.sha256(output.read_bytes())}")
    if failed:
        console.print(f"[red]failed[/red], and named in the output: {escape(', '.join(failed))}")
        raise typer.Exit(code=2)


def _bench_run(
    settings: Settings,
    projects: Sequence[bench.BenchProject],
    document: dict[str, Any],
    output: Path,
    advisories: _BenchAdvisories,
) -> list[str]:
    """Scan every project without a result. The output is written after each one, so that a run
    that breaks leaves what it had."""
    _write_whole(output, held_out.to_bytes(document))
    for project, row in zip(projects, document["projects"], strict=True):
        if row["scan"] is not None or row["error"]:
            continue
        console.print(f"scanning {escape(project.name)} at {project.commit[:12]}")
        try:
            outcome = run_scan(
                settings,
                ScanRequest(
                    target=project.repo,
                    commit=project.commit,
                    model=False,
                    osv=advisories.snapshot(),
                ),
            )
            row["scan"] = payload(outcome.result, outcome.usage)
        except Exception as exc:  # one project's crash must not lose the others
            row["error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        _write_whole(output, held_out.to_bytes(document))
    document["finished"] = True
    document["ended"] = datetime.now(UTC).isoformat(timespec="seconds")
    _write_whole(output, held_out.to_bytes(document))
    return [row["name"] for row in document["projects"] if row["error"]]


def _tool() -> dict[str, object]:
    """Which vexproof this is. The commit is None if it does not run from its own checkout."""
    package = Path(__file__).resolve().parent
    commit, changed = None, False
    try:
        top = Path(run_git(["rev-parse", "--show-toplevel"], cwd=package))
        if top.resolve() / "src" / "vexproof" == package:
            commit = run_git(["rev-parse", "HEAD"], cwd=package)
            changed = bool(run_git(["status", "--porcelain"], cwd=top))
    except GitError:
        pass
    return {"name": "vexproof", "version": __version__, "commit": commit, "changed": changed}


def _refuse_existing(*paths: Path) -> None:
    for path in paths:
        if path.exists():
            raise IngestError(f"{path} exists, and a result is never overwritten")


def _write_whole(path: Path, data: bytes) -> None:
    """Replace the file in one step, so that an interruption never leaves half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    partial.write_bytes(data)
    partial.replace(path)


@app.command("bench-list")
def bench_list_command(
    output: Annotated[Path, typer.Argument(help="The output of bench-run")],
    listed: Annotated[Path, typer.Option("--list", help="Write the list to label here (CSV)")],
    key: Annotated[Path, typer.Option(help="Write the key here; Curation must not see it")],
) -> None:
    """Step 2 of a held-out evaluation: draw the mixed list that Curation labels.

    It holds every clear and "never loaded" claim and as many other alerts of the same projects,
    in random order, and does not say which is which. Publish both hashes before labelling starts.
    """
    try:
        _refuse_existing(listed, key)
        data = output.read_bytes()
        seed = secrets.token_hex(16)
        drawn = held_out.draw(held_out.load_output(data), seed)
        if not drawn.listed:
            raise IngestError("the run made no clear and no never-loaded claim: nothing to label")
        _write_whole(listed, held_out.list_bytes(drawn))
        _write_whole(key, held_out.key_bytes(drawn, seed, data))
    except (VexproofError, OSError) as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    console.print(f"output {held_out.sha256(data)}")
    console.print(f"list   {held_out.sha256(listed.read_bytes())}  {escape(str(listed))}")
    console.print(f"key    {held_out.sha256(key.read_bytes())}  {escape(str(key))}")
    console.print("Publish the hashes. Curation gets the list only, in the sealed repository.")
    if drawn.short:
        console.print(
            "[yellow]There were fewer other alerts than scored ones, so all of them are on the"
            " list.[/yellow] Say so with the result, and not to Curation before."
        )


@app.command("bench-score")
def bench_score_command(
    output: Annotated[Path, typer.Argument(help="The output of bench-run")],
    listed: Annotated[Path, typer.Option("--list", help="The list that was labelled")],
    key: Annotated[Path, typer.Option(help="The key that bench-list wrote")],
    observations: Annotated[
        Path, typer.Option(help="The sealed folder of <project>/{sweep,workload}.json")
    ],
    labels: Annotated[Path, typer.Option(help="The sealed folder of <project>.yaml labels")],
    allow_missing: Annotated[
        list[str] | None,
        typer.Option(help="Score although this project lacks observations (repeatable)"),
    ] = None,
    markdown: Annotated[Path | None, typer.Option(help="Write the report here")] = None,
    json_out: Annotated[Path | None, typer.Option("--json", help="Write the results here")] = None,
) -> None:
    """Step 3 of a held-out evaluation: score the output against the sealed runs and labels.

    Scans nothing. Exits with 0 if the target of ADR 0030 is met, 1 if it is not, and 2 if
    nothing could be scored or a project failed.
    """
    try:
        _refuse_existing(*(p for p in (markdown, json_out) if p))
        data = output.read_bytes()
        drawn = held_out.checked_draw(data, listed.read_bytes(), key.read_bytes())
        document = held_out.load_output(data)
        names = [p["name"] for p in document["projects"]]
        result = held_out.score_output(
            document,
            drawn,
            {name: bench.load_runs(observations / name) for name in names},
            {name: bench.load_labels(labels / f"{name}.yaml") for name in names},
            allow_missing or (),
        )
    except (VexproofError, OSError) as exc:
        console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc
    _render_bench(result)
    target = held_out.target(result)
    console.print(target.text)
    if markdown:
        report = bench.render_markdown(result) + f"\n## Target\n\n{target.text}\n"
        markdown.write_text(report, encoding="utf-8")
        console.print(f"wrote {escape(str(markdown))}")
    if json_out:
        results = {
            **bench.to_json(result),
            "output_sha256": held_out.sha256(data),
            "target": {"met": target.met, "text": target.text},
        }
        json_out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {escape(str(json_out))}")
    if result.failed:
        raise typer.Exit(code=2)
    if not target.met:
        raise typer.Exit(code=1)


@app.command("serve")
def serve_command(
    host: Annotated[str, typer.Option(help="Interface to listen on")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on")] = 8000,
) -> None:
    """Start the web app: run scans from the browser and read their results."""
    try:
        import uvicorn  # noqa: PLC0415 - the web group is optional

        from vexproof.web.app import create_app  # noqa: PLC0415
    except ImportError as exc:
        console.print("[red]error:[/red] the web app needs its extras: uv sync --group web")
        raise typer.Exit(code=2) from exc
    configure_logging()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        console.print(
            "[yellow]note:[/yellow] listening beyond this computer. Anyone who can reach it can "
            "start scans, which clone repositories and may call your model API. Clears can still "
            "only be approved from this computer."
        )
    console.print(f"vexproof web app on http://{escape(host)}:{port}")
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


@app.command("mcp")
def mcp_command() -> None:
    """Serve scans and evidence to Claude Code or another MCP client, over stdio."""
    configure_logging()  # to stderr: stdout carries the protocol
    try:
        from vexproof.mcp_server.server import serve  # noqa: PLC0415 - the mcp extra is optional
    except ImportError as exc:
        # to stderr as well, where MCP clients look when a server does not start
        Console(stderr=True).print("the MCP server needs its extra: uv sync --extra mcp")
        raise typer.Exit(code=2) from exc
    serve()


@app.command("version")
def version_command() -> None:
    """Print the vexproof version."""
    console.print(__version__)
