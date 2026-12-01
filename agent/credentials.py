"""The agent's settings from AgentCore Identity, on AgentCore Runtime. The
deployment names each setting's provider in `AGENTCORE_CREDENTIAL_<NAME>_NAME`."""

import os

from bedrock_agentcore.identity.auth import requires_api_key

PREFIX = "AGENTCORE_CREDENTIAL_"
SUFFIX = "_NAME"


def providers() -> dict[str, str]:
    """Each setting kept in Identity, with its provider's name."""
    return {
        name.removeprefix(PREFIX).removesuffix(SUFFIX): provider
        for name, provider in os.environ.items()
        if name.startswith(PREFIX) and name.endswith(SUFFIX)
    }


def on_runtime() -> bool:
    """Say whether the agent runs on AgentCore Runtime, which names the providers
    of its settings."""
    return bool(providers())


def fetch(names: list[str] | None = None) -> None:
    """Put each setting's value, fetched from its provider in Identity on the
    request's thread, into the setting: every setting the deployment names, or
    only those given. The decorator makes its client when applied, so it's applied
    here, never at import."""
    for name, provider in providers().items():
        if names is not None and name not in names:
            continue
        fetched = requires_api_key(provider_name=provider)(given)
        os.environ[name] = fetched()


def given(*, api_key: str) -> str:
    """The key Identity gives the function it's applied to."""
    return api_key
