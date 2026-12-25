import os

import httpx
import pytest
from fakes import call, scripted_model, text

from mini_harness.builtin import Workspace
from mini_harness.loop import run
from mini_harness.model import Model, ModelError
from mini_harness.terminal import allow_all
from mini_harness.tools import Toolbox


def test_tool_result_goes_back_to_the_model(tmp_path):
    (tmp_path / "a.txt").write_text("the answer is 42")
    model, requests = scripted_model(call("read_file", {"path": "a.txt"}, id="call_7"), text("42"))
    messages = [{"role": "user", "content": "what is the answer?"}]

    assert run(model, Toolbox(Workspace(tmp_path).tools(), allow_all), messages) == "42"
    assert requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call_7",
        "content": "the answer is 42",
    }
    assert requests[1]["tools"] == requests[0]["tools"]
    assert model.requests == 2


def test_error_inside_a_200_response_is_raised():
    body = {
        "choices": [{"finish_reason": "error", "error": {"code": 502, "message": "overloaded"}}]
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    with pytest.raises(ModelError, match="502: overloaded"):
        Model("test/model", "key", transport=transport).reply([], [])


def test_reasoning_blocks_are_sent_back_unchanged(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    reply = call("read_file", {"path": "a.txt"})
    reply["reasoning_details"] = [{"type": "reasoning.encrypted", "data": "c2lnbmVk"}]
    model, requests = scripted_model(reply, text("done"))

    run(
        model,
        Toolbox(Workspace(tmp_path).tools(), allow_all),
        [{"role": "user", "content": "read a.txt"}],
    )

    assert requests[1]["messages"][1] == reply


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (502, {"message": "bad gateway"}, "HTTP 502"),
        (200, {"choices": []}, "HTTP 200"),
        (400, {"error": {"code": 400, "message": "failed", "metadata": {"raw": "why"}}}, "why"),
        (200, {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}, "empty"),
        (200, {"choices": [{"message": {"content": "He"}, "finish_reason": "length"}]}, "cut off"),
    ],
)
def test_a_reply_that_is_no_use_is_an_error(status, body, message):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=body))
    with pytest.raises(ModelError, match=message):
        Model("test/model", "key", transport=transport).reply([], [])


def test_broken_characters_do_not_end_the_conversation(tmp_path):
    (tmp_path / os.fsdecode(b"caf\xe9.txt")).write_text("")
    model, requests = scripted_model(call("search", {}), text("half an emoji: \ud83d"), text("ok"))
    messages = [{"role": "user", "content": "list the files"}]
    toolbox = Toolbox(Workspace(tmp_path).tools(), allow_all)

    run(model, toolbox, messages)
    messages.append({"role": "user", "content": "and now?"})
    assert run(model, toolbox, messages) == "ok"
    assert requests[1]["messages"][-1]["content"] == "caf?.txt"
