import httpx
import pytest
from fakes import call, scripted_model, text

from mini_harness.loop import run
from mini_harness.model import Model, ModelError
from mini_harness.tools import READ_FILE, Toolbox


def test_tool_result_goes_back_to_the_model(tmp_path):
    (tmp_path / "a.txt").write_text("the answer is 42")
    model, requests = scripted_model(
        call("read_file", {"path": str(tmp_path / "a.txt")}, id="call_7"), text("42")
    )
    messages = [{"role": "user", "content": "what is the answer?"}]

    assert run(model, Toolbox([READ_FILE]), messages) == "42"
    assert requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call_7",
        "content": "the answer is 42",
    }
    assert requests[1]["tools"] == requests[0]["tools"]
    assert model.requests == 2


def test_error_inside_a_200_response_is_raised():
    body = {"choices": [{"finish_reason": "error", "error": {"code": 502, "message": "overloaded"}}]}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    with pytest.raises(ModelError, match="502: overloaded"):
        Model("test/model", "key", transport=transport).reply([], [])


def test_reasoning_blocks_are_sent_back_unchanged(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    reply = call("read_file", {"path": str(tmp_path / "a.txt")})
    reply["reasoning_details"] = [{"type": "reasoning.encrypted", "data": "c2lnbmVk"}]
    model, requests = scripted_model(reply, text("done"))

    run(model, Toolbox([READ_FILE]), [{"role": "user", "content": "read a.txt"}])

    assert requests[1]["messages"][1] == reply
