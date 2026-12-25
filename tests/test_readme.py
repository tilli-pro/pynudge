"""The README: its sections, what it must say, and that its Python code runs.

The code runs against the fake transport, with the catalogue the README itself declares.
"""

import ast
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

import httpx
import pytest

import pynudge
import pynudge.testing
from pynudge import AsyncNudgeClient, NudgeClient, NudgeRequest, NudgeResponse
from pynudge.testing import AsyncFakeTransport, FakeTemplate, FakeTransport

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
BLOCKS: list[str] = re.findall(r"^```python\n(.*?)^```$", README, re.MULTILINE | re.DOTALL)

LOG_ID = "00000000-0000-4000-8000-000000000001"


def section(heading: str) -> str:
    for part in re.split(r"^## ", README, flags=re.MULTILINE)[1:]:
        if part.startswith(f"{heading}\n"):
            return part
    raise AssertionError(f"README has no section {heading}")


def declared_templates() -> list[FakeTemplate]:
    """The value of the `templates = [...]` the README declares."""
    for block in BLOCKS:
        for node in ast.parse(block).body:
            if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "templates":
                expression = compile(ast.Expression(node.value), "README.md", "eval")
                return eval(expression, {"FakeTemplate": FakeTemplate})
    raise AssertionError("README declares no templates")


def answer_reads(request: NudgeRequest) -> NudgeResponse | None:
    """What the fake does not model. A send is left to it."""
    body: object
    match request.operation:
        case "stats.list":
            entry = {
                "guid": LOG_ID,
                "scheduledOn": "2026-10-11T09:30:00",
                "status": 4,
                "statusText": "Delivered",
                "clicksCount": 0,
            }
            body = {"data": {"pageData": [entry]}}
        case "stats.details":
            body = {"data": {"id": LOG_ID, "status": "Delivered", "mergeTags": None}}
        case "preferences.get" | "preferences.history":
            body = [{"preferenceType": "newsletter", "channel": "Email", "isSubscribed": True}]
        case "preferences.update":
            body = {"data": {"success": True}}
        case _:
            return None
    return NudgeResponse(200, {}, body)


def test_every_python_block_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    templates = declared_templates()
    fakes: list[FakeTransport] = []

    def with_fake(options: dict[str, Any], fake_type: type[FakeTransport]) -> dict[str, Any]:
        options.pop("http_client", None)
        if options.get("transport") is None:
            fakes.append(fake_type(templates=templates, intercept=answer_reads))
            options["transport"] = fakes[-1]
        return options

    class Client(NudgeClient):
        def __init__(self, **options: Any) -> None:
            super().__init__(**with_fake(options, FakeTransport))

    class AsyncClient(AsyncNudgeClient):
        def __init__(self, **options: Any) -> None:
            super().__init__(**with_fake(options, AsyncFakeTransport))

    def no_network(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("a README block reached for the network")

    monkeypatch.setattr(pynudge, "NudgeClient", Client)
    monkeypatch.setattr(pynudge, "AsyncNudgeClient", AsyncClient)
    monkeypatch.setattr(httpx.Client, "send", no_network)
    monkeypatch.setattr(httpx.AsyncClient, "send", no_network)
    monkeypatch.setenv("NUDGE_API_KEY", "test-api-key")
    monkeypatch.delenv("NUDGE_BASE_URL", raising=False)

    namespace: dict[str, object] = {"__name__": "readme"}
    assert BLOCKS
    for number, block in enumerate(BLOCKS, start=1):
        exec(compile(block, f"README.md python block {number}", "exec"), namespace)

    assert any(fake.sent for fake in fakes)


def test_blocks_import_only_public_names() -> None:
    public = {"pynudge": pynudge.__all__, "pynudge.testing": pynudge.testing.__all__}
    for block in BLOCKS:
        for node in ast.walk(ast.parse(block)):
            if isinstance(node, ast.ImportFrom) and node.module in public:
                for alias in node.names:
                    assert alias.name in public[node.module], alias.name
            elif isinstance(node, ast.ImportFrom):
                assert node.module is not None
                assert node.module.split(".")[0] in sys.stdlib_module_names, node.module
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] in sys.stdlib_module_names, alias.name


def test_sections_are_in_order() -> None:
    assert re.findall(r"^## (.+)$", README, re.MULTILINE) == [
        "Install",
        "Client",
        "Send",
        "Idempotency",
        "Stats",
        "Preferences",
        "Errors",
        "Testing with the fake transport",
        "Differences from nudge.js",
        "Security notes",
        "Licence",
    ]


def test_names_every_export() -> None:
    for name in pynudge.__all__:
        assert re.search(rf"\b{name}\b", README), name


@pytest.mark.parametrize(
    ("code", "retryable"),
    [
        ("unauthorized", "no"),
        ("not-found", "no"),
        ("invalid", "no"),
        ("rejected", "no"),
        ("conflict", "no"),
        ("rate-limited", "yes"),
        ("server", "when safe"),
        ("network", "when safe"),
        ("timeout", "when safe"),
    ],
)
def test_tabulates_each_error_code(code: str, retryable: str) -> None:
    row = rf"^\| `{code}` \|[^|]+\| {retryable} \|$"
    assert re.search(row, section("Errors"), re.MULTILINE)


def test_names_the_policy_outcomes_on_the_rejected_row() -> None:
    row = next(line for line in section("Errors").splitlines() if line.startswith("| `rejected`"))
    for number in ("138", "146", "147", "148", "149"):
        assert number in row


def test_documents_every_field_of_the_error() -> None:
    errors = section("Errors")
    for field in pynudge.NudgeError.__annotations__:
        assert f"`{field}`" in errors, field
