import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from context import files, server

SOURCE_KEYS = {"file", "system", "owner", "reviewed"}


def test_a_term_is_found_whatever_its_case():
    lower, upper = server.lookup_term("unattended"), server.lookup_term("UNATTENDED")
    assert lower == upper
    assert lower["term"] == "Unattended"
    assert lower["definition"].startswith("Out of your sight and out of your reach")
    assert lower["sections"] == [5]


def test_an_unknown_term_gets_the_terms_the_glossary_defines():
    found = server.lookup_term("hovercraft")
    assert found["unknown_term"] == "hovercraft"
    assert "Unattended" in found["terms_defined"]
    assert len(found["terms_defined"]) == len(files.GLOSSARY["terms"])


@pytest.mark.parametrize("record", ["claim", "policy", "previous_claim"])
def test_each_records_fields_are_described(record):
    found = server.describe_fields(record)
    assert found["record"] == record
    assert found["fields"]
    assert all("meaning" in field for field in found["fields"])


@pytest.mark.parametrize(
    ("plan", "deductible"), [("economy", 100.0), ("premium", 50.0), ("first", 0.0)]
)
def test_each_plan_comes_with_its_deductible_and_the_add_ons(plan, deductible):
    found = server.get_plan(plan)
    assert found["plan"]["plan"] == plan
    assert found["plan"]["deductible"] == deductible
    assert found["deductible_applies_to"] == ["baggage", "emergency_medical"]
    assert [a["add_on"] for a in found["add_ons"]] == [
        "adventure_sports",
        "pre_existing_waiver",
        "electronics_plus",
    ]


def test_the_claim_rules():
    rules = [rule["rule"] for rule in server.get_claim_rules()["rules"]]
    assert rules == [
        "filing_window",
        "pre_existing_look_back",
        "repeat_claims",
        "meals_without_receipts",
    ]


def test_a_reference_search_needs_every_word_whatever_its_case():
    [found] = server.search_reference_data("lisbon STRIKE")["facts"]
    assert found["topic"] == "events"
    assert "air traffic controllers" in found["fact"]
    assert server.search_reference_data("lisbon hurricane")["facts"] == []


def test_a_document_search_finds_sections_of_both_documents():
    found = server.search_documents("deductible")["sections"]
    assert {section["document"] for section in found} == {
        "policy_wording",
        "claims_manual",
    }
    for section in found:
        assert section["file"] == f"{section['document']}.md"
        assert set(section) == {"document", "number", "title", "file"}


def test_a_section_is_read_by_its_number():
    found = server.read_section("claims_manual", 14)
    assert (found["number"], found["title"]) == (14, "Records")
    assert found["text"].startswith("Every decision record holds")
    assert (found["file"], found["version"]) == ("claims_manual.md", "2026.2")


def test_a_section_that_doesnt_exist_is_refused_naming_it():
    with pytest.raises(ToolError, match="Section 99 of claims_manual not found"):
        server.read_section("claims_manual", 99)


ANSWERS = [
    lambda: server.lookup_term("unattended"),
    lambda: server.lookup_term("hovercraft"),
    lambda: server.describe_fields("claim"),
    lambda: server.get_plan("premium"),
    server.get_claim_rules,
    lambda: server.search_reference_data("lisbon"),
    lambda: server.search_documents("deductible"),
    lambda: server.read_section("policy_wording", 3),
]


@pytest.mark.parametrize("answer", ANSWERS)
def test_every_answer_names_its_files_with_their_source(answer):
    sources = answer()["sources"]
    assert sources
    for source in sources:
        assert set(source) == SOURCE_KEYS
        assert all(source.values())


def test_a_document_search_names_both_documents():
    sources = server.search_documents("hovercraft")["sources"]
    assert [s["file"] for s in sources] == ["policy_wording.md", "claims_manual.md"]
    assert sources[1]["system"] == "Claims operations"


def test_no_section_holds_front_matter():
    for document in files.DOCUMENTS.values():
        for section in document["sections"]:
            assert "reviewed:" not in section["text"]
            assert "version:" not in section["text"]
    assert [s["number"] for s in files.DOCUMENTS["claims_manual"]["sections"]] == list(
        range(1, 15)
    )


def test_the_files_were_read_once_at_import(monkeypatch):
    def unreadable(*args, **kwargs):
        raise OSError("the files can't be read")

    monkeypatch.setattr(Path, "read_text", unreadable)
    assert server.lookup_term("unattended")["term"] == "Unattended"
    assert server.read_section("claims_manual", 14)["title"] == "Records"


def tools():
    return asyncio.run(server.build_server().list_tools())


def test_the_server_has_seven_read_only_tools():
    listed = tools()
    assert [tool.name for tool in listed] == [
        "lookup_term",
        "describe_fields",
        "get_plan",
        "get_claim_rules",
        "search_reference_data",
        "search_documents",
        "read_section",
    ]
    for tool in listed:
        assert tool.annotations is not None
        assert tool.annotations.readOnlyHint is True
        assert tool.description
        assert "\n" not in tool.description
        schema = tool.inputSchema
        assert sorted(schema.get("required", [])) == sorted(schema["properties"])


@dataclass
class Context:
    """A Lambda invocation's context, which the context layer never reads."""

    function_name: str = "undercover-context"
    function_version: str = "$LATEST"
    invoked_function_arn: str = "arn:aws:lambda:us-east-1:123456789012:function:x"
    memory_limit_in_mb: int = 512
    aws_request_id: str = "request-1"
    log_group_name: str = "/aws/lambda/undercover-context"
    log_stream_name: str = "stream-1"
    identity: None = None
    client_context: None = None

    def get_remaining_time_in_millis(self) -> int:
        return 30_000


HOST = "abcdefgh.lambda-url.us-east-1.on.aws"


def function_url_event(message):
    """An MCP message posted to /mcp as a Lambda Function URL sends it, in the
    payload format 2.0."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/mcp",
        "rawQueryString": "",
        "headers": {
            "host": HOST,
            "x-forwarded-proto": "https",
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        },
        "requestContext": {
            "domainName": HOST,
            "http": {
                "method": "POST",
                "path": "/mcp",
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.7",
                "userAgent": "pytest",
            },
            "requestId": "request-1",
            "routeKey": "$default",
            "stage": "$default",
        },
        "body": json.dumps(message),
        "isBase64Encoded": False,
    }


@pytest.fixture
def lambda_loop():
    """An event loop for the main thread, as a Lambda runtime's fresh process has,
    which Mangum runs each event on."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield
    asyncio.set_event_loop(None)
    loop.close()


def answer(message):
    response = server.handler(function_url_event(message), Context())
    assert response["statusCode"] == 200
    return json.loads(response["body"])["result"]


@pytest.mark.usefixtures("lambda_loop")
def test_the_lambda_handler_answers_function_url_events_again_and_again():
    listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert len(answer(listing)["tools"]) == 7
    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "get_claim_rules", "arguments": {}},
    }
    result = answer(call)
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["rules"]
