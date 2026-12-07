import httpx
import pytest
from openai import BadRequestError

from agent.domain.errors import AgentError, ErrorKind
from agent.infrastructure.llm.errors import foundry_errors


def bad_request(code: str, inner: dict | None = None) -> BadRequestError:
    body = {"message": "rechazado", "code": code, "innererror": {"content_filter_result": inner or {}}}
    response = httpx.Response(400, request=httpx.Request("POST", "https://foundry/chat/completions"), json={"error": body})
    return BadRequestError("rechazado", response=response, body=body)


def test_a_prompt_rejected_by_the_content_filter_says_which_category():
    inner = {"jailbreak": {"detected": True, "filtered": True}, "hate": {"filtered": False, "severity": "safe"}}
    with pytest.raises(AgentError) as raised, foundry_errors():
        raise bad_request("content_filter", inner)
    assert raised.value.kind is ErrorKind.CONTENT_FILTERED
    assert raised.value.detail.endswith("jailbreak")


def test_any_other_bad_request_is_an_upstream_error():
    with pytest.raises(AgentError) as raised, foundry_errors():
        raise bad_request("invalid_value")
    assert raised.value.kind is ErrorKind.UPSTREAM
