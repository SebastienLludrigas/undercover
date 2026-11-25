"""UnderCover's context layer: an MCP server over data governance's seven files, with
seven read-only tools. Every answer names the files it came from, each with its
system, owner and review date, in `sources`.

`build_server` makes the server, and `handler` serves one request on AWS Lambda
behind a Function URL."""

from typing import Any, Literal

from mangum import Mangum
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from context.files import (
    CLAIM_RULES,
    DATA_DICTIONARY,
    DOCUMENTS,
    GLOSSARY,
    PLANS,
    REFERENCE_DATA,
)

Document = Literal["policy_wording", "claims_manual"]


def source(file: str, found: dict[str, Any]) -> dict[str, Any]:
    """A file with its system, owner and review date."""
    return {"file": file, **found["source"]}


def document_source(name: str) -> dict[str, Any]:
    """A document's file with its source."""
    return source(f"{name}.md", DOCUMENTS[name])


def matches(query: str, text: str) -> bool:
    """Whether the text contains every word of the query, whatever its case."""
    return all(word in text.lower() for word in query.lower().split())


def lookup_term(term: str) -> dict[str, Any]:
    """Define a term of the policy wording, with the sections it comes from."""
    sources = [source("glossary.yaml", GLOSSARY)]
    for entry in GLOSSARY["terms"]:
        if entry["term"].lower() == term.strip().lower():
            return {**entry, "sources": sources}
    terms = [entry["term"] for entry in GLOSSARY["terms"]]
    return {"unknown_term": term, "terms_defined": terms, "sources": sources}


def describe_fields(
    record: Literal["claim", "policy", "previous_claim"],
) -> dict[str, Any]:
    """Describe what each field of a claim, a policy or a previous claim means."""
    found = next(r for r in DATA_DICTIONARY["records"] if r["record"] == record)
    return {**found, "sources": [source("data_dictionary.yaml", DATA_DICTIONARY)]}


def get_plan(plan: Literal["economy", "premium", "first"]) -> dict[str, Any]:
    """Get a plan's limits, waiting periods and deductible, and the add-ons."""
    return {
        "plan": next(p for p in PLANS["plans"] if p["plan"] == plan),
        "deductible_applies_to": PLANS["deductible_applies_to"],
        "add_ons": PLANS["add_ons"],
        "sources": [source("plans.yaml", PLANS)],
    }


def get_claim_rules() -> dict[str, Any]:
    """Get the rules claims operations applies to every claim."""
    return {
        "rules": CLAIM_RULES["rules"],
        "sources": [source("claim_rules.yaml", CLAIM_RULES)],
    }


def search_reference_data(query: str) -> dict[str, Any]:
    """Find outside facts, such as storms, strikes and prices, containing every word."""
    facts = [
        {"topic": topic["topic"], "fact": fact}
        for topic in REFERENCE_DATA["topics"]
        for fact in topic["facts"]
        if matches(query, fact)
    ]
    return {
        "query": query,
        "facts": facts,
        "sources": [source("reference_data.yaml", REFERENCE_DATA)],
    }


def search_documents(query: str) -> dict[str, Any]:
    """Find the sections of the wording and the manual containing every word."""
    found = [
        {
            "document": section["document"],
            "number": section["number"],
            "title": section["title"],
            "file": f"{name}.md",
        }
        for name, document in DOCUMENTS.items()
        for section in document["sections"]
        if matches(query, f"{section['title']} {section['text']}")
    ]
    sources = [document_source(name) for name in DOCUMENTS]
    return {"query": query, "sections": found, "sources": sources}


def read_section(document: Document, number: int) -> dict[str, Any]:
    """Read one numbered section of the policy wording or the claims manual."""
    for section in DOCUMENTS[document]["sections"]:
        if section["number"] == number:
            return {
                **section,
                "file": f"{document}.md",
                "version": DOCUMENTS[document]["version"],
                "sources": [document_source(document)],
            }
    raise ToolError(f"Section {number} of {document} not found")


TOOLS = [
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
]


def build_server(security: TransportSecuritySettings | None = None) -> FastMCP:
    """Build the server, stateless with JSON responses, with every tool read-only."""
    server = FastMCP(
        "undercover-context",
        stateless_http=True,
        json_response=True,
        transport_security=security,
    )
    for tool in TOOLS:
        server.add_tool(tool, annotations=ToolAnnotations(readOnlyHint=True))
    return server


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Serve one request on AWS Lambda. Mangum runs the app's lifespan around each
    request and FastMCP's session manager runs only once, so each request gets a
    fresh server; the Function URL's IAM auth guards its host, not DNS rebinding
    protection."""
    server = build_server(
        TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )
    app = Mangum(server.streamable_http_app(), lifespan="auto")
    return app(event, context)
