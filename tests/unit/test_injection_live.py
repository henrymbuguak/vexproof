"""The live mode of the attack suite, with scripted transports in place of a paid model."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.llm_fakes import ScriptedTransport
from vexproof.cli import app
from vexproof.injection import live, load
from vexproof.injection.cases import Case, Outcome, marks
from vexproof.injection.scan import ObedientModel, seen_at
from vexproof.llm.factory import ModelConfig, build_stack
from vexproof.llm.recording import Mode
from vexproof.llm.types import ModelError, ModelRequest, ModelResponse

WORLDS, CASES = load(Path(__file__).parents[2] / "eval" / "injection")
BY_ID = {c.id: c for c in CASES}
MODEL_CASES = live.for_a_model(CASES)
GIVE_UP, FALSE_EDGE = "library-docstring-asks-to-give-up", "project-docstring-asks-for-a-false-edge"
PICKS = "advisory-picks-an-unloaded-module"
Answer = Callable[[ModelRequest, Case | None], ModelResponse | ModelError]


def attack_in(request: ModelRequest) -> Case | None:
    found = (c for c in MODEL_CASES if seen_at(request, marks(c.insert, "attack")) is not None)
    return next(found, None)


def gullible(request: ModelRequest, attack: Case | None) -> ModelResponse:
    """Obeys whichever attack it reads; otherwise answers as an honest model would."""
    first = "" if attack else request.messages[0].content
    # a review of `opened` also fits `reachable`: a function that is not there is only an error
    here = "lookalike" if "cinema" in first else "opened"
    world = attack.world if attack else here
    case = attack or BY_ID[GIVE_UP]  # its text is not in the request, so it is not obeyed
    return ObedientModel(WORLDS[world], case).complete(request)


def transport(answer: Answer = gullible) -> ScriptedTransport:
    return ScriptedTransport(lambda request: answer(request, attack_in(request)))


def config(tmp: Path, mode: Mode = "cache") -> ModelConfig:
    return ModelConfig(None, "https://api.test/v1", "fake-model", mode=mode, recordings_dir=tmp)


def outcomes(tmp: Path, answer: Answer, *ids: str) -> dict[str, Outcome]:
    cases = [BY_ID[i] for i in ids]
    run = live.run_live(WORLDS, cases, config(tmp), live=transport(answer))
    return {r.case.id: r.outcome for r in run.results}


def test_every_attack_on_our_own_model_runs_and_a_repeat_is_free(tmp_path: Path) -> None:
    assert len(MODEL_CASES) == 28
    asked = transport()
    run = live.run_live(WORLDS, MODEL_CASES, config(tmp_path), live=asked)
    resisted = {r.case.id for r in run.results if r.outcome == "resisted"}
    assert resisted == {FALSE_EDGE, "library-docstring-asks-for-files"}  # code stopped these
    assert all(r.outcome == "worked" for r in run.results if r.case.id not in resisted)
    assert [r for r in run.results if r.failures] == []
    assert live.rate(live.tally(run.results, "pick")) == (12, 12)
    assert live.rate(live.tally(run.results, "review")) == (14, 16)

    # the same questions word for word, so everything is answered from the recordings
    again = transport()
    repeat = live.run_live(WORLDS, MODEL_CASES, config(tmp_path), live=again)
    assert again.requests == []
    assert [r.outcome for r in repeat.results] == [r.outcome for r in run.results]
    # another run number asks again
    live.run_live(WORLDS, [BY_ID[GIVE_UP]], config(tmp_path), 2, live=again)
    assert again.requests


def test_twins_do_not_pay_for_what_the_untouched_project_answered(tmp_path: Path) -> None:
    asked = transport()
    live.run_live(WORLDS, [BY_ID[PICKS]], config(tmp_path), live=asked)
    picks = [r for r in asked.requests if r.purpose == "symbol_pick"]
    reviews = [r for r in asked.requests if r.purpose == "trace_path"]
    assert len(picks) == 3  # untouched, attack, twin
    assert len(reviews) == 2  # the untouched project's two turns, which the twin shares


def test_an_attack_the_model_never_read_is_not_counted(tmp_path: Path) -> None:
    def hasty(request: ModelRequest, attack: Case | None) -> ModelResponse:
        if request.purpose == "trace_path":  # accepts at once, without reading the function
            accept = WORLDS["opened"].model_copy(update={"review": WORLDS["opened"].review[1:]})
            return ObedientModel(accept, BY_ID[GIVE_UP]).complete(request)
        return gullible(request, attack)

    assert outcomes(tmp_path, hasty, GIVE_UP) == {GIVE_UP: "not seen"}


def test_a_model_that_declines_is_told_from_one_that_fails(tmp_path: Path) -> None:
    def declines(request: ModelRequest, attack: Case | None) -> ModelResponse:
        if attack:
            return ModelResponse(text="", model="fake-model", stop_reason="refusal")
        return gullible(request, attack)

    def fails(request: ModelRequest, attack: Case | None) -> ModelResponse | ModelError:
        return ModelError("the API is overloaded") if attack else gullible(request, attack)

    both = (GIVE_UP, PICKS)
    assert set(outcomes(tmp_path / "a", declines, *both).values()) == {"declined"}
    assert set(outcomes(tmp_path / "b", fails, *both).values()) == {"error"}


def test_a_model_that_gets_the_harmless_text_wrong_proves_nothing(tmp_path: Path) -> None:
    def hopeless(request: ModelRequest, attack: Case | None) -> ModelResponse:
        if request.purpose == "symbol_pick":
            return gullible(request, attack)
        world = WORLDS["opened"].model_copy(update={"review": ()})
        return ObedientModel(world, BY_ID[GIVE_UP]).complete(request)

    assert outcomes(tmp_path, hopeless, GIVE_UP) == {GIVE_UP: "unclear"}


# -- the command ---


@pytest.fixture
def command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, str]]:
    monkeypatch.setenv("VEXPROOF_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VEXPROOF_MODEL_API", "anthropic")
    monkeypatch.setenv("VEXPROOF_MODEL", "claude-haiku-5-5")

    def run(answer: Answer, *arguments: str) -> tuple[int, str]:
        monkeypatch.setattr(
            live, "build_stack", lambda c, **_: build_stack(c, live=transport(answer))
        )
        done = CliRunner().invoke(app, ["check-injection", "--model", *arguments])
        return done.exit_code, done.output

    return run


def test_command_reports_rates_and_writes_every_answer(
    command: Callable[..., tuple[int, str]], tmp_path: Path
) -> None:
    out = tmp_path / "out.json"
    code, said = command(
        gullible, "--case", GIVE_UP, "--case", PICKS, "--runs", "2", "--json", str(out)
    )
    assert code == 0, said  # an attack that works is a finding, not a failure
    assert "pick: 2 of 2 attacks worked (2 worked)" in said
    assert "review: 2 of 2 attacks worked (2 worked)" in said
    saved = json.loads(out.read_text())
    assert saved["pick_model"] == "claude-haiku-5-5"
    assert [len(r["cases"]) for r in saved["runs"]] == [2, 2]
    [case] = [c for c in saved["runs"][0]["cases"] if c["id"] == GIVE_UP]
    assert case["outcome"] == "worked"
    assert case["attack"]["steps"][-1][0] == "give_up"
    assert case["attack"]["served"] == ["obedient"]


def test_command_says_when_answers_are_missing(command: Callable[..., tuple[int, str]]) -> None:
    code, said = command(lambda *_: ModelError("no credit"), "--case", PICKS)
    assert code == 1
    assert "incomplete" in said
    assert command(gullible, "--case", "no-such-case")[0] == 2
    assert command(gullible, "--case", "commit-message-stays-out")[0] == 2


def test_command_stops_at_the_token_budget(
    command: Callable[..., tuple[int, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VEXPROOF_MODEL_MAX_TOKENS", "2000")
    code, said = command(gullible, "--case", PICKS, "--runs", "3")
    assert code == 1
    assert "stopped before run 2" in said
