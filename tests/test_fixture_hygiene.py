"""The fixtures are public: placeholder data only."""

import json
import re
from pathlib import Path

import pytest
from fixture_outcomes import placeholder_id

ROOT = Path(__file__).parent.parent
FIXTURE_FILES = sorted((ROOT / "tests" / "fixtures").glob("*.json"))
README = ROOT / "README.md"
PUBLIC_FILES = [*FIXTURE_FILES, *([README] if README.exists() else [])]

FIXTURE_NAME = re.compile(r"[a-z]+(\.[a-z]+)?\.[a-z0-9-]+")
# A wire spec and its sections, never a server file.
SOURCE = re.compile(r"[a-z-]+\.md §[0-9.]+(, §[0-9.]+)*(; [a-z-]+\.md §[0-9.]+(, §[0-9.]+)*)*")

GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
PLACEHOLDER_GUID = re.compile(r"00000000-0000-4000-8000-[0-9]{12}")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![0-9A-Za-z])\+?[0-9]{10,15}(?![0-9A-Za-z])")
AUTHORIZATION = re.compile(r"""authorization["'`]?\s*:\s*["'`]""", re.IGNORECASE)


def violations(text: str) -> dict[str, list[str]]:
    return {
        "guids": [g for g in GUID.findall(text) if not PLACEHOLDER_GUID.fullmatch(g)],
        "emails": [e for e in EMAIL.findall(text) if not e.endswith("@example.com")],
        # GUIDs first: a last group of twelve digits is not a phone number.
        "phones": [
            p for p in PHONE.findall(GUID.sub(" ", text)) if not p.startswith(("+1555", "1555"))
        ],
        "authorization": AUTHORIZATION.findall(text),
    }


CLEAN: dict[str, list[str]] = {"guids": [], "emails": [], "phones": [], "authorization": []}


@pytest.mark.parametrize("path", PUBLIC_FILES, ids=lambda path: path.name)
def test_public_files_hold_placeholders_only(path: Path) -> None:
    assert violations(path.read_text(encoding="utf-8")) == CLEAN


def test_real_looking_values_are_flagged() -> None:
    text = (
        '{"id":"0A1B2C3D-0000-4000-8000-000000000001","to":"someone@example.org",'
        '"phone":"+12025550123","Authorization":"x"}'
    )
    assert violations(text) == {
        "guids": ["0A1B2C3D-0000-4000-8000-000000000001"],
        "emails": ["someone@example.org"],
        "phones": ["+12025550123"],
        "authorization": ['Authorization":"'],
    }


def test_the_placeholders_pass() -> None:
    text = json.dumps(
        {
            "id": placeholder_id(999999999999),
            "to": "recipient-1@example.com",
            "phone": "+15550100001",
            "bare": "15550100002",
        }
    )
    assert violations(text) == CLEAN


@pytest.mark.parametrize("path", FIXTURE_FILES, ids=lambda path: path.stem)
def test_a_fixture_has_the_fixture_shape(path: Path) -> None:
    assert FIXTURE_NAME.fullmatch(path.stem)
    fixture = json.loads(path.read_text(encoding="utf-8"))
    assert list(fixture) == ["origin", "source", "request", "response"]
    assert fixture["origin"] in ("derived", "recorded")
    assert SOURCE.fullmatch(fixture["source"])
    request, response = fixture["request"], fixture["response"]
    assert request["method"] in ("GET", "POST")
    assert request["path"] and not request["path"].startswith("/")
    assert all(isinstance(value, str) for value in request.get("query", {}).values())
    assert type(response["status"]) is int
    assert all(isinstance(value, str) for value in response["headers"].values())
