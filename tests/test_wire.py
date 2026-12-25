import pytest

from pynudge._wire import (
    CHANNEL_CODE,
    CHANNEL_QUERY_NAME,
    PREFERENCE_CHANNELS,
    channel_from_code,
    digits_only,
    from_wire_tags,
    is_guid,
    is_list,
    is_record,
    read_field,
    read_number,
    read_string,
    to_wire_tags,
)

G1 = "00000000-0000-4000-8000-000000000001"


@pytest.mark.parametrize(
    "value,expected",
    [({}, True), ({"a": 1}, True), ([], False), (None, False), ("x", False), (5, False)],
)
def test_is_record(value: object, expected: bool):
    assert is_record(value) is expected


@pytest.mark.parametrize(
    "value,expected", [([], True), ([1], True), ({}, False), (None, False), ("x", False)]
)
def test_is_list(value: object, expected: bool):
    assert is_list(value) is expected


def test_read_field_ignores_case():
    assert read_field({"ErrCode": 112}, "errCode") == 112
    assert read_field({"errcode": 112}, "ERRCODE") == 112
    assert read_field({"errCode": 112}, "ErrCode") == 112


def test_read_field_takes_the_first_matching_key():
    assert read_field({"Error": "first", "error": "second"}, "error") == "first"
    assert read_field({"other": 1, "error": "second", "Error": "x"}, "ERROR") == "second"


def test_read_field_skips_a_key_that_is_not_a_string():
    assert read_field({1: "a", None: "b", b"error": "c", "Error": "d"}, "error") == "d"
    assert read_field({1: "a"}, "error") is None


@pytest.mark.parametrize("body", [[], [{"error": "x"}], None, "error", 5, {"other": 1}])
def test_read_field_without_the_key_is_none(body: object):
    assert read_field(body, "error") is None


def test_read_string_takes_text_only():
    assert read_string({"Name": "x"}, "name") == "x"
    assert read_string({"Name": ""}, "name") == ""
    assert read_string({"Name": 5}, "name") is None
    assert read_string({}, "name") is None


@pytest.mark.parametrize(
    "value,expected",
    [(5, 5), (0, 0), (1.5, 1.5), (True, None), (False, None), ("5", None), (None, None)],
)
def test_read_number(value: object, expected: object):
    result = read_number({"N": value}, "n")
    assert result == expected and type(result) is type(expected)


@pytest.mark.parametrize("value", [G1, "ABCDEF00-abcd-4000-8000-00000000000F"])
def test_one_guid(value: str):
    assert is_guid(value)


@pytest.mark.parametrize(
    "value",
    ["", f"{G1},{G1}", f" {G1}", f"{G1}\n", f"{{{G1}}}", G1.replace("-", ""), "x", None, 1],
)
def test_not_one_guid(value: object):
    assert not is_guid(value)


@pytest.mark.parametrize(
    "code,channel",
    [
        (0, "email"),
        (1, "sms"),
        (2, "whatsapp"),
        (3, "push"),
        (4, "ivr"),
        (1.0, "sms"),  # JSON does not tell 1.0 from 1
        (5, None),
        (-1, None),
        (1.5, None),
        (float("nan"), None),
        (True, None),
        ("1", None),
        (None, None),
    ],
)
def test_channel_from_code(code: object, channel: str | None):
    assert channel_from_code(code) == channel


def test_to_wire_tags_keeps_the_key_order():
    assert to_wire_tags({"zeta": "1", "alpha": "2", "mid": ""}) == [
        {"tagName": "zeta", "tagValue": "1"},
        {"tagName": "alpha", "tagValue": "2"},
        {"tagName": "mid", "tagValue": ""},
    ]
    assert to_wire_tags({}) == []


def test_from_wire_tags_turns_a_tag_list_back_into_a_mapping():
    tags = from_wire_tags(
        [
            {"tagName": "zeta", "tagValue": "1"},
            {"TagName": "alpha", "TagValue": "2"},
            {"tagName": "zeta", "tagValue": "3"},
        ]
    )
    assert tags == {"zeta": "3", "alpha": "2"}
    assert list(tags or {}) == ["zeta", "alpha"]
    assert from_wire_tags([]) == {}


@pytest.mark.parametrize(
    "value",
    [
        None,
        "x",
        {},
        [None],
        [["a", "b"]],
        [{"tagName": "a"}],
        [{"tagValue": "a"}],
        [{"tagName": "a", "tagValue": 1}],
        [{"tagName": 1, "tagValue": "a"}],
    ],
)
def test_from_wire_tags_refuses_anything_but_name_and_value_pairs(value: object):
    assert from_wire_tags(value) is None


def test_channel_codes():
    assert dict(CHANNEL_CODE) == {"email": 0, "sms": 1, "whatsapp": 2, "push": 3, "ivr": 4}
    for name, code in CHANNEL_CODE.items():
        assert channel_from_code(code) == name


def test_query_names_of_the_four_send_channels():
    assert dict(CHANNEL_QUERY_NAME) == {
        "email": "Email",
        "sms": "SMS",
        "whatsapp": "WhatsApp",
        "ivr": "IVR",
    }


def test_preference_channels_are_listed_by_wire_number():
    assert PREFERENCE_CHANNELS == (
        "email",
        "sms",
        "whatsapp",
        "push",
        "ivr",
        "webform",
        "print",
        "wallet",
    )
    for name, code in CHANNEL_CODE.items():
        assert PREFERENCE_CHANNELS[code] == name


@pytest.mark.parametrize(
    "value,expected", [("+1 (555) 010-0001", "15550100001"), ("abc", ""), ("", ""), ("١2", "2")]
)
def test_digits_only(value: str, expected: str):
    assert digits_only(value) == expected
