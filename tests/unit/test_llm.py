from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import httpx2
import openai
import pytest
from pydantic import BaseModel, ConfigDict

from tests.llm_fakes import ScriptedTransport
from vexproof.llm.budget import BudgetTransport, Usage, UsageReport
from vexproof.llm.factory import ModelConfig, ModelStack, build_stack, list_models
from vexproof.llm.meta import Api, MetaTransport
from vexproof.llm.pricing import PRICES, price_lookup
from vexproof.llm.recording import RecordingTransport
from vexproof.llm.structured import StructuredCaller, strict_schema
from vexproof.llm.types import (
    BudgetExceededError,
    Message,
    ModelError,
    ModelOutputInvalidError,
    ModelReplayMissError,
    ModelRequest,
    ModelResponse,
    ToolCall,
    ToolSpec,
    is_local_endpoint,
)

BASE = "https://api.test/v1"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    score: int = 0
    note: str | None = None


def _request(user: str = "hello", purpose: str = "test") -> ModelRequest:
    return ModelRequest.single(
        purpose=purpose,
        prompt_version="test.v1",
        system="system",
        user=user,
        schema_name="Answer",
        schema=strict_schema(Answer),
        max_output_tokens=100,
    )


# -- request identity and schema ---------------------------------------------------------------


def test_request_key_changes_with_every_input() -> None:
    base = _request()
    assert base.key("m") == _request().key("m")
    assert base.key("m") != base.key("other-model")
    assert base.key("m") != _request(user="changed").key("m")


def test_single_message_key_is_unchanged_since_v0_1_0() -> None:
    # Computed with the v0.1.0 code, when a request was one system and one user string. Every
    # recording made then is stored under such a key; if this changes, none of them replays.
    legacy = ModelRequest.single(
        purpose="symbol_pick",
        prompt_version="symbol_pick.v1",
        system="You are a vulnerability analyst.",
        user='<advisory id="GHSA-x">Ünïcode “quotes”</advisory>',
        schema_name="SymbolPick",
        schema={
            "type": "object",
            "properties": {"selected": {"type": "array"}},
            "required": ["selected"],
        },
    )
    expected = "13ecfbcde5d4636f2c670549163a3a2d5312d933a0a7ae28db4461899bc6366b"
    assert legacy.key("muse-spark-open:cloud") == expected
    # size and cache hints are not part of a request's identity
    hinted = dataclasses.replace(legacy, max_output_tokens=16_000, cache_points=(0,))
    assert hinted.key("muse-spark-open:cloud") == expected


def test_conversations_and_tools_have_keys_of_their_own() -> None:
    single = _request()
    turns = (Message("user", "hello"), Message("assistant", "hi"), Message("user", "more"))
    conversation = dataclasses.replace(single, messages=turns)
    assert conversation.key("m") != single.key("m")
    assert conversation.user == "more"
    assert dataclasses.replace(conversation, messages=turns[:1]).key("m") == single.key("m")
    tool = ToolSpec("search", "find a path", {"type": "object"})
    with_tool = dataclasses.replace(single, tools=(tool,))
    assert with_tool.key("m") != single.key("m")  # a tool makes it a new request
    renamed = dataclasses.replace(single, tools=(dataclasses.replace(tool, name="other"),))
    assert renamed.key("m") != with_tool.key("m")
    assert not with_tool.is_single


@pytest.mark.parametrize(
    ("messages", "cache_points"),
    [((), ()), ((Message("assistant", "hi"),), ()), ((Message("user", "hi"),), (1,))],
)
def test_malformed_requests_are_refused(
    messages: tuple[Message, ...], cache_points: tuple[int, ...]
) -> None:
    with pytest.raises(ValueError, match="message"):
        dataclasses.replace(_request(), messages=messages, cache_points=cache_points)


def test_strict_schema_requires_everything_and_forbids_extras() -> None:
    schema = strict_schema(Answer)
    assert schema["required"] == ["name", "score", "note"]
    assert schema["additionalProperties"] is False
    assert "title" not in schema
    assert all("default" not in prop for prop in schema["properties"].values())


# -- recording ---------------------------------------------------------------------------------


def test_cache_mode_records_then_replays(tmp_path: Path) -> None:
    live = ScriptedTransport([{"name": "first"}])
    recorder = RecordingTransport(live, tmp_path, "cache")
    first = recorder.complete(_request())
    second = recorder.complete(_request())
    assert not first.replayed
    assert second.replayed
    assert second.text == first.text
    assert len(live.requests) == 1
    rows = (tmp_path / "test.jsonl").read_text().splitlines()
    assert json.loads(rows[0])["prompt_version"] == "test.v1"
    # a fresh process replays from disk without a live transport
    replay = RecordingTransport(None, tmp_path, "replay", model="fake-model")
    assert replay.model == "fake-model"
    assert replay.complete(_request()).text == first.text


def test_replay_mode_never_calls_and_misses_loudly(tmp_path: Path) -> None:
    replay = RecordingTransport(None, tmp_path, "replay", model="fake-model")
    with pytest.raises(ModelReplayMissError, match=r"test\.v1"):
        replay.complete(_request())
    # recordings of another model are not reused
    RecordingTransport(ScriptedTransport([{"name": "x"}]), tmp_path, "cache").complete(_request())
    other = RecordingTransport(None, tmp_path, "replay", model="muse-spark-1.2")
    with pytest.raises(ModelReplayMissError):
        other.complete(_request())


def test_live_mode_always_calls_and_never_records(tmp_path: Path) -> None:
    live = ScriptedTransport([{"name": "a"}, {"name": "b"}])
    recorder = RecordingTransport(live, tmp_path, "live")
    assert recorder.complete(_request()).text != recorder.complete(_request()).text
    assert not (tmp_path / "test.jsonl").exists()


def test_recording_transport_validates_arguments(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="live transport"):
        RecordingTransport(None, tmp_path, "cache")
    with pytest.raises(ValueError, match="model name"):
        RecordingTransport(None, tmp_path, "replay")


class _FixedTransport:
    model = "fake-model"

    def __init__(self, response: ModelResponse) -> None:
        self.response = response

    def complete(self, request: ModelRequest) -> ModelResponse:
        return self.response


def test_recordings_keep_stop_reasons_cache_tokens_and_tool_calls(tmp_path: Path) -> None:
    rich = ModelResponse(
        text="",
        model="fake-model",
        input_tokens=40,
        output_tokens=12,
        tool_calls=(ToolCall("t1", "search", {"avoid": ["a.b"], "through": []}),),
        stop_reason="tool_use",
        cache_read_tokens=900,
        cache_write_tokens=60,
        latency_ms=1234,
    )
    RecordingTransport(_FixedTransport(rich), tmp_path, "cache").complete(_request())
    replay = RecordingTransport(None, tmp_path, "replay", model="fake-model")
    back = replay.complete(_request())
    assert back == dataclasses.replace(rich, replayed=True, latency_ms=0)  # latency is not kept


def test_a_plain_answer_is_recorded_exactly_as_before(tmp_path: Path) -> None:
    plain = ModelResponse(text='{"name": "x"}', model="fake-model", input_tokens=5, output_tokens=2)
    RecordingTransport(_FixedTransport(plain), tmp_path, "cache").complete(_request())
    (row,) = [json.loads(line) for line in (tmp_path / "test.jsonl").read_text().splitlines()]
    assert set(row["response"]) == {"text", "model", "input_tokens", "output_tokens"}


def test_recordings_from_v0_1_0_still_load(tmp_path: Path) -> None:
    old_row = {
        "key": _request().key("fake-model"),
        "prompt_version": "test.v1",
        "response": {
            "text": '{"name": "old"}',
            "model": "fake-model",
            "input_tokens": 7,
            "output_tokens": 3,
        },
    }
    (tmp_path / "test.jsonl").write_text(json.dumps(old_row) + "\n")
    back = RecordingTransport(None, tmp_path, "replay", model="fake-model").complete(_request())
    assert (back.text, back.stop_reason, back.tool_calls, back.replayed) == (
        '{"name": "old"}',
        "",
        (),
        True,
    )


# -- budget ------------------------------------------------------------------------------------


def test_budget_counts_tokens_and_stops_before_overspending(tmp_path: Path) -> None:
    budget = BudgetTransport(ScriptedTransport(lambda _: {"name": "x"}), max_tokens=200)
    budget.complete(_request())  # 120 tokens
    budget.complete(_request(purpose="other"))  # 240: over budget, but only checked before calls
    with pytest.raises(BudgetExceededError, match="200"):
        budget.complete(_request())
    report = budget.report
    assert report.total.calls == 2
    assert report.total.input_tokens == 200
    assert report.by_purpose["test"].output_tokens == 20


def test_replayed_answers_cost_nothing(tmp_path: Path) -> None:
    recorder = RecordingTransport(ScriptedTransport([{"name": "x"}]), tmp_path, "cache")
    prices, _ = price_lookup(1e6, 0)  # $1 per input token, to make the arithmetic visible
    budget = BudgetTransport(recorder, max_tokens=10**6, prices=prices)
    budget.complete(_request())
    budget.complete(_request())
    total = budget.report.total
    assert (total.calls, total.replayed, total.input_tokens) == (2, 1, 100)
    assert total.recorded_input_tokens == 100  # what the replayed answer cost when recorded
    assert budget.report.cost_usd() == 100
    assert budget.report.cost_usd(fresh=True) == 200


def test_cost_is_unknown_without_a_price() -> None:
    report = UsageReport({"x": Usage(calls=1, input_tokens=1_000_000, output_tokens=500_000)})
    assert report.cost_usd() is None  # no prices given
    unpriced = BudgetTransport(ScriptedTransport(lambda _: {"name": "x"}), 10**6, PRICES.get)
    unpriced.complete(_request())  # "fake-model" has no list price
    assert unpriced.report.cost_usd() is None


def _claude_reply(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> ModelResponse:
    return ModelResponse(
        text='{"name": "x"}',
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
    )


def test_each_call_is_priced_at_its_models_list_rates() -> None:
    replies = [
        _claude_reply("claude-opus-5-5", input_tokens=1_000, output_tokens=500),
        # a cache-heavy call: reads at 0.05x input on Opus 5.5, writes at 1.25x
        _claude_reply(
            "claude-opus-5-5",
            input_tokens=200,
            cache_read_tokens=10_000,
            cache_write_tokens=1_000,
            output_tokens=100,
        ),
        # a refusal fallback answered from another model: priced at that model's rates
        _claude_reply("claude-sonnet-5-5", input_tokens=1_000, output_tokens=500),
    ]

    class Replies:
        model = "claude-opus-5-5"

        def complete(self, request: ModelRequest) -> ModelResponse:
            return replies.pop(0)

    budget = BudgetTransport(Replies(), 10**6, PRICES.get)
    for _ in range(3):
        budget.complete(_request())
    opus = (1_000 * 4 + 500 * 20) / 1e6 + (200 * 4 + 10_000 * 0.2 + 1_000 * 5 + 100 * 20) / 1e6
    sonnet = (1_000 * 2 + 500 * 10) / 1e6
    assert budget.report.cost_usd() == pytest.approx(opus + sonnet)
    total = budget.report.total
    assert (total.cache_read_tokens, total.cache_write_tokens) == (10_000, 1_000)
    assert total.tokens == 1_000 + 500 + 200 + 10_000 + 1_000 + 100 + 1_000 + 500  # the budget


def test_haiku_is_priced_by_prompt_length_one_request_at_a_time() -> None:
    haiku = PRICES["claude-haiku-5-5"]
    short = haiku.cost(
        input_tokens=60_000, cache_read_tokens=40_000, cache_write_tokens=0, output_tokens=1_000
    )
    assert short == pytest.approx((60_000 * 0.10 + 40_000 * 0.01 + 1_000 * 0.50) / 1e6)
    long = haiku.cost(  # one token over 100,000, counting cache reads: every token at long rates
        input_tokens=60_001, cache_read_tokens=40_000, cache_write_tokens=0, output_tokens=1_000
    )
    assert long == pytest.approx((60_001 * 0.50 + 40_000 * 0.05 + 1_000 * 2.50) / 1e6)


def test_flat_prices_override_the_list_for_every_model() -> None:
    prices, source = price_lookup(1.25, 4.25)
    assert "VEXPROOF_PRICE" in source
    flat = prices("claude-opus-5-5")
    assert flat is not None
    assert flat.cost(
        input_tokens=1_000_000, cache_read_tokens=0, cache_write_tokens=0, output_tokens=0
    ) == pytest.approx(1.25)
    listed, source = price_lookup(None, 4.25)  # both are needed
    assert listed("claude-opus-5-5") == PRICES["claude-opus-5-5"]
    assert "list prices checked" in source


# -- structured output -------------------------------------------------------------------------


def test_structured_caller_parses_fenced_json() -> None:
    caller = StructuredCaller(
        ScriptedTransport(['```json\n{"name": "n", "score": 2, "note": null}\n```'])
    )
    answer = caller.ask(Answer, purpose="t", prompt_version="t.v1", system="s", user="u")
    assert answer == Answer(name="n", score=2)


def test_structured_caller_repairs_once() -> None:
    live = ScriptedTransport(["not json", {"name": "fixed", "score": 1, "note": None}])
    answer = StructuredCaller(live).ask(
        Answer, purpose="t", prompt_version="t.v1", system="s", user="u"
    )
    assert answer.name == "fixed"
    assert "previous reply was not valid" in live.requests[1].user


def test_structured_caller_gives_up_after_one_repair() -> None:
    live = ScriptedTransport(["nope", {"name": "x", "unexpected": True}])
    with pytest.raises(ModelOutputInvalidError, match="Answer"):
        StructuredCaller(live).ask(Answer, purpose="t", prompt_version="t.v1", system="s", user="u")


# -- factory -----------------------------------------------------------------------------------


def _config(tmp_path: Path, **changes: object) -> ModelConfig:
    values: dict[str, object] = {
        "api_key": None,
        "base_url": BASE,
        "model": "muse-spark-1.1",
        "api": "responses",
        "recordings_dir": tmp_path,
    }
    values.update(changes)
    return ModelConfig(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:11434/v1", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://[::1]:11434/v1", True),
        ("http://host.docker.internal:11434/v1", True),
        ("https://api.meta.ai/v1", False),
        ("https://localhost.example.com/v1", False),
    ],
)
def test_is_local_endpoint(url: str, local: bool) -> None:
    assert is_local_endpoint(url) is local


def test_local_server_needs_no_key(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        base_url="http://localhost:11434/v1",
        model="llama3.1:8b",
        api="chat",
        timeout_s=600.0,
        workers=1,
    )
    assert config.ready
    stack = build_stack(config)
    assert (stack.label, stack.workers) == ("llama3.1:8b", 1)


def test_build_stack_needs_a_key_unless_replaying(tmp_path: Path) -> None:
    with pytest.raises(ModelError, match="MODEL_API_KEY"):
        build_stack(_config(tmp_path))
    replay = build_stack(_config(tmp_path, mode="replay"))
    assert replay.label == "muse-spark-1.1"
    live = build_stack(_config(tmp_path, api_key="k"))
    assert live.label == "muse-spark-1.1"


def _client(*responses: httpx2.Response) -> tuple[openai.OpenAI, list[httpx2.Request]]:
    """An OpenAI SDK client whose HTTP layer replays `responses` in order and keeps requests.

    The SDK uses its own HTTP stack (httpx2), so respx cannot see it; a mock transport can.
    """
    queue = list(responses)
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return queue.pop(0)

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return openai.OpenAI(api_key="k", base_url=BASE, max_retries=0, http_client=http), seen


def _model(model_id: str) -> dict[str, object]:
    return {"id": model_id, "object": "model", "created": 0, "owned_by": "meta"}


def test_list_models() -> None:
    body = {"object": "list", "data": [_model("muse-spark-1.2"), _model("muse-spark-1.1")]}
    client, seen = _client(httpx2.Response(200, json=body))
    assert list_models("k", BASE, client) == ["muse-spark-1.1", "muse-spark-1.2"]
    assert str(seen[0].url) == f"{BASE}/models"
    client, _ = _client(httpx2.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(ModelError, match="could not list models"):
        list_models("k", BASE, client)


# -- Meta transport over HTTP ------------------------------------------------------------------

RESPONSES_BODY = {
    "id": "resp_1",
    "object": "response",
    "created_at": 0,
    "model": "muse-spark-1.1",
    "status": "completed",
    "parallel_tool_calls": False,
    "tool_choice": "auto",
    "tools": [],
    "output": [
        {
            "type": "message",
            "id": "msg_1",
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": '{"name": "r"}', "annotations": []}],
        }
    ],
    "usage": {
        "input_tokens": 11,
        "output_tokens": 7,
        "total_tokens": 18,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    },
}
CHAT_BODY = {
    "id": "c1",
    "object": "chat.completion",
    "created": 0,
    "model": "muse-spark-1.1",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": '{"name": "c"}'},
        }
    ],
    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
}


def _meta(
    *responses: httpx2.Response, api: Api = "responses"
) -> tuple[MetaTransport, list[httpx2.Request]]:
    client, seen = _client(*responses)
    transport = MetaTransport(
        api_key="k", base_url=BASE, model="muse-spark-1.1", api=api, client=client
    )
    return transport, seen


def test_meta_responses_api_sends_strict_schema() -> None:
    meta, seen = _meta(httpx2.Response(200, json=RESPONSES_BODY))
    response = meta.complete(_request())
    assert (response.text, response.input_tokens, response.output_tokens) == (
        '{"name": "r"}',
        11,
        7,
    )
    assert str(seen[0].url) == f"{BASE}/responses"
    sent = json.loads(seen[0].content)
    assert sent["store"] is False
    assert sent["instructions"] == "system"
    assert sent["text"]["format"]["strict"] is True
    assert sent["text"]["format"]["name"] == "Answer"
    assert seen[0].headers["authorization"] == "Bearer k"


def test_meta_chat_api() -> None:
    meta, seen = _meta(httpx2.Response(200, json=CHAT_BODY), api="chat")
    response = meta.complete(_request())
    assert (response.text, response.input_tokens) == ('{"name": "c"}', 5)
    assert str(seen[0].url) == f"{BASE}/chat/completions"
    sent = json.loads(seen[0].content)
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["messages"][0] == {"role": "system", "content": "system"}


def test_meta_sends_one_message_exactly_as_before_and_reports_why_it_stopped() -> None:
    meta, seen = _meta(httpx2.Response(200, json=RESPONSES_BODY))
    response = meta.complete(_request())
    assert json.loads(seen[0].content)["input"] == "hello"  # a plain string, as in v0.1.0
    assert response.stop_reason == "end_turn"
    assert response.latency_ms >= 0
    chat, _ = _meta(httpx2.Response(200, json=CHAT_BODY), api="chat")
    assert chat.complete(_request()).stop_reason == "end_turn"


def test_meta_sends_a_whole_conversation() -> None:
    turns = (Message("user", "hello"), Message("assistant", "hi"), Message("user", "more"))
    conversation = dataclasses.replace(_request(), messages=turns)
    meta, seen = _meta(httpx2.Response(200, json=RESPONSES_BODY))
    meta.complete(conversation)
    assert json.loads(seen[0].content)["input"] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": "more"},
    ]
    chat, sent = _meta(httpx2.Response(200, json=CHAT_BODY), api="chat")
    chat.complete(conversation)
    assert [m["role"] for m in json.loads(sent[0].content)["messages"]] == [
        "system",
        "user",
        "assistant",
        "user",
    ]


def test_meta_reports_truncation_as_max_tokens() -> None:
    cut = {**RESPONSES_BODY, "status": "incomplete"}
    cut["incomplete_details"] = {"reason": "max_output_tokens"}
    meta, _ = _meta(httpx2.Response(200, json=cut))
    assert meta.complete(_request()).stop_reason == "max_tokens"
    long_chat = json.loads(json.dumps(CHAT_BODY))  # a deep copy, so the shared fixture is untouched
    long_chat["choices"][0]["finish_reason"] = "length"
    chat, _ = _meta(httpx2.Response(200, json=long_chat), api="chat")
    assert chat.complete(_request()).stop_reason == "max_tokens"


def test_meta_refuses_schemaless_requests_without_calling() -> None:
    meta, seen = _meta()
    with pytest.raises(ModelError, match="needs a response schema"):
        meta.complete(dataclasses.replace(_request(), schema={}))
    assert seen == []


_SEARCH = ToolSpec(
    "search",
    "find a path",
    {
        "type": "object",
        "properties": {"avoid": {"type": "array", "items": {"type": "string"}}},
        "required": ["avoid"],
        "additionalProperties": False,
    },
)


def _tool_request() -> ModelRequest:
    return ModelRequest(
        purpose="trace_path",
        prompt_version="t.v1",
        system="system",
        messages=(
            Message("user", "start"),
            Message("assistant", '{"tool": "search", "input": {"avoid": []}}'),
            Message(
                "user",
                "",
                blocks=({"type": "tool_result", "tool_use_id": "call-1", "content": "none"},),
            ),
        ),
        tools=(_SEARCH,),
    )


@pytest.mark.parametrize("api", ["responses", "chat"])
def test_meta_refuses_tools_instead_of_losing_the_calls(api: Api) -> None:
    # tools described as text did not work: no path review on Muse Spark took a step (ADR 0026)
    meta, seen = _meta(api=api)
    with pytest.raises(ModelError, match="cannot call tools"):
        meta.complete(_tool_request())
    assert seen == []


def test_meta_retries_transient_errors() -> None:
    meta, seen = _meta(
        httpx2.Response(429, json={"error": {"message": "slow down"}}),
        httpx2.Response(200, json=RESPONSES_BODY),
    )
    assert meta.complete(_request()).text == '{"name": "r"}'
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "rejected the API key"),
        (403, "denied access"),
        (404, "check-model"),
        (402, "billing"),
        (400, "Model API error 400"),
    ],
)
def test_meta_error_messages(status: int, message: str) -> None:
    meta, seen = _meta(httpx2.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(ModelError, match=message):
        meta.complete(_request())
    assert len(seen) == 1  # not retried


OLLAMA = "http://localhost:11434/v1"
# The shape Ollama's OpenAI-compatible /v1/chat/completions returns
OLLAMA_CHAT_BODY = {
    "id": "chatcmpl-123",
    "object": "chat.completion",
    "created": 1761700000,
    "model": "llama3.1:8b",
    "system_fingerprint": "fp_ollama",
    "choices": [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": '{"name": "local", "score": 1, "note": null}',
            },
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 420, "completion_tokens": 25, "total_tokens": 445},
}


def _local(*responses: httpx2.Response) -> tuple[MetaTransport, list[httpx2.Request]]:
    queue = list(responses)
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        reply = queue.pop(0)
        if reply.status_code == 599:  # stand-in for "nothing is listening"
            raise httpx2.ConnectError("connection refused", request=request)
        return reply

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    client = openai.OpenAI(api_key="local", base_url=OLLAMA, max_retries=0, http_client=http)
    transport = MetaTransport(
        api_key="local", base_url=OLLAMA, model="llama3.1:8b", api="chat", client=client
    )
    return transport, seen


def test_ollama_chat_structured_output() -> None:
    meta, seen = _local(httpx2.Response(200, json=OLLAMA_CHAT_BODY))
    caller = StructuredCaller(meta)
    answer = caller.ask(Answer, purpose="t", prompt_version="t.v1", system="s", user="u")
    assert answer == Answer(name="local", score=1)
    assert str(seen[0].url) == f"{OLLAMA}/chat/completions"
    sent = json.loads(seen[0].content)
    assert sent["model"] == "llama3.1:8b"
    assert sent["response_format"]["json_schema"]["strict"] is True


def test_local_server_errors_say_what_to_do() -> None:
    down, seen = _local(*[httpx2.Response(599)] * 4)
    with pytest.raises(ModelError, match=r"localhost:11434.*ollama serve"):
        down.complete(_request())
    assert len(seen) == 4
    missing, _ = _local(httpx2.Response(404, json={"error": {"message": "model not found"}}))
    with pytest.raises(ModelError, match=r"ollama pull llama3\.1:8b"):
        missing.complete(_request())


def test_meta_gives_up_on_persistent_server_errors() -> None:
    meta, seen = _meta(*[httpx2.Response(503, json={"error": {"message": "down"}})] * 4)
    with pytest.raises(ModelError, match="unavailable after retries"):
        meta.complete(_request())
    assert len(seen) == 4


def test_localhost_model_server_through_a_container_alias() -> None:
    from vexproof.config import Settings
    from vexproof.service import model_config

    def base(**env: str) -> str:
        return model_config(Settings.model_validate(env)).base_url

    ollama = {"VEXPROOF_MODEL_BASE_URL": "http://localhost:11434/v1"}
    assert base(**ollama) == "http://localhost:11434/v1"
    alias = {**ollama, "VEXPROOF_LOCALHOST_ALIAS": "host.docker.internal"}
    assert base(**alias) == "http://host.docker.internal:11434/v1"
    remote = {"VEXPROOF_MODEL_BASE_URL": "https://api.meta.ai/v1"}
    assert base(**remote, VEXPROOF_LOCALHOST_ALIAS="x") == "https://api.meta.ai/v1"
    assert base(VEXPROOF_MODEL_BASE_URL="http://127.0.0.1/v1", VEXPROOF_LOCALHOST_ALIAS="h") == (
        "http://h/v1"
    )


def test_trace_budgets_come_from_settings(tmp_path: Path) -> None:
    from vexproof.config import Settings
    from vexproof.llm.budget import TargetBudget
    from vexproof.service import model_config

    assert model_config(Settings.model_validate({})).target_budget == TargetBudget(12, 150_000, 300)
    env = {
        "VEXPROOF_TRACE_MAX_TURNS": "5",
        "VEXPROOF_TRACE_MAX_INPUT_TOKENS": "9000",
        "VEXPROOF_TRACE_MAX_SECONDS": "30",
        "VEXPROOF_MODEL_MODE": "replay",
        "VEXPROOF_CACHE_DIR": str(tmp_path),
    }
    config = model_config(Settings.model_validate(env))
    assert config.target_budget == TargetBudget(5, 9000, 30)
    assert build_stack(config).target_budget == TargetBudget(5, 9000, 30)
    assert build_stack(config).investigate
    off = model_config(Settings.model_validate({**env, "VEXPROOF_TRACE_INVESTIGATE": "false"}))
    assert not build_stack(off).investigate


def test_investigations_are_off_unless_asked_for() -> None:
    from vexproof.config import Settings

    assert Settings.model_fields["trace_investigate"].default is False


def test_path_review_can_run_on_its_own_model_and_effort(tmp_path: Path) -> None:
    """ADR 0018: picks on one model, path review on another; one budget covers both, and each
    model's answers are recorded and replayed under its own name."""
    from vexproof.llm.types import Message

    answer = ModelResponse(text='{"name": "ok"}', model="pick-model", input_tokens=10)
    review = ModelResponse(text="done", model="trace-model", input_tokens=20)
    picks = ScriptedTransport([answer], model="pick-model")
    traces = ScriptedTransport([review], model="trace-model")
    config = ModelConfig(
        api_key=None,
        base_url="https://api.test/v1",
        model="pick-model",
        recordings_dir=tmp_path / "model",
        effort="high",
        trace_model="trace-model",
        trace_effort="medium",
    )
    stack = build_stack(config, live=picks, live_trace=traces)
    assert (stack.label, stack.trace_label) == ("pick-model", "trace-model")

    def run(s: ModelStack) -> None:
        s.caller.ask(Answer, purpose="symbol_pick", prompt_version="p.v1", system="s", user="u")
        assert s.tracer is not None
        s.tracer.converse(
            purpose="trace_path",
            prompt_version="t.v1",
            system="s",
            messages=[Message("user", "start")],
            tools=(),
        )

    run(stack)
    assert [r.effort for r in picks.requests] == ["high"]
    assert [r.effort for r in traces.requests] == ["medium"]
    assert {k: u.calls for k, u in stack.budget.report.by_purpose.items()} == {
        "symbol_pick": 1, "trace_path": 1
    }  # fmt: skip
    replayed = build_stack(dataclasses.replace(config, mode="replay"))
    run(replayed)  # both answers come back from their own model's recordings
    assert replayed.budget.report.total.replayed == 2


def test_one_model_for_both_purposes_needs_no_second_caller(tmp_path: Path) -> None:
    config = ModelConfig(
        api_key=None, base_url="https://api.test/v1", model="m", recordings_dir=tmp_path
    )
    stack = build_stack(config, live=ScriptedTransport([], model="m"))
    assert stack.trace_caller is None
    assert stack.tracer is stack.caller
    assert stack.trace_label == "m"
    same = dataclasses.replace(config, trace_model="m", trace_effort="low")
    assert build_stack(same, live=ScriptedTransport([], model="m")).trace_caller is not None


def test_trace_model_comes_from_settings() -> None:
    from vexproof.config import Settings
    from vexproof.service import model_config

    env = {"VEXPROOF_TRACE_MODEL": "claude-sonnet-5-5", "VEXPROOF_TRACE_EFFORT": "high"}
    config = model_config(Settings.model_validate(env))
    assert (config.trace_model, config.trace_effort) == ("claude-sonnet-5-5", "high")
    assert model_config(Settings.model_validate({"VEXPROOF_TRACE_MODEL": ""})).trace_model is None


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> ModelConfig:
    """The model settings of someone who set only `env`."""
    from vexproof.config import Settings
    from vexproof.service import model_config

    for name in ("VEXPROOF_MODEL", "VEXPROOF_MODEL_API", "VEXPROOF_TRACE_MODEL", "MODEL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return model_config(Settings(_env_file=None, **env))  # type: ignore[arg-type]


def test_claude_is_the_default_but_never_used_unasked(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR 0026. The SDK would find a key set for something else, so it must not be enough."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "set-for-another-tool")
    bare = _settings(monkeypatch)
    assert (bare.api, bare.model, bare.effort) == ("anthropic", "claude-haiku-5-5", "high")
    assert (bare.trace_model, bare.trace_effort) == ("claude-sonnet-5-5", None)
    assert not bare.ready
    assert build_stack(bare).trace_label == "claude-sonnet-5-5"  # `--model` asks for it
    assert _settings(monkeypatch, VEXPROOF_MODEL_API="anthropic").ready


def test_a_named_model_reviews_too_unless_told_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    named = _settings(monkeypatch, VEXPROOF_MODEL="claude-opus-5-5")
    assert (named.ready, named.trace_model, named.effort) == (True, None, None)
    assert build_stack(named).trace_label == "claude-opus-5-5"


def test_settings_from_before_the_change_say_what_to_do(monkeypatch: pytest.MonkeyPatch) -> None:
    old = _settings(monkeypatch, VEXPROOF_MODEL="muse-spark-1.1", MODEL_API_KEY="k")
    with pytest.raises(ModelError, match="VEXPROOF_MODEL_API to `responses` or `chat`"):
        build_stack(old)


def test_other_providers_pick_functions_and_review_nothing(tmp_path: Path) -> None:
    config = _config(tmp_path, api="chat", trace_model="another", api_key="k")
    stack = build_stack(config)
    assert not stack.reviews
    assert stack.tracer is None
    assert (stack.label, stack.trace_label) == ("muse-spark-1.1", "")
