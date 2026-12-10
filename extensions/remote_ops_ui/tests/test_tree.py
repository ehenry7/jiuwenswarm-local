# coding: utf-8
"""The render tree must satisfy the same rules the browser enforces."""

from __future__ import annotations

from jiuwenswarm.extensions_v2.webui.schema import validate_root

from remote_ops_ui.tree import ACTION_BIND, ACTION_FORGET, ACTION_REFRESH, build_tree

ROW = {
    "key": "deploy@10.0.0.5:22",
    "name": "prod-api",
    "remote_root": "/srv/app",
    "mode": "remote_only",
    "status": "bound",
    "via": "connect",
}
SECOND = dict(ROW, key="ops@10.0.0.9:22", name="staging", status="observed", via="command")


def walk(node):
    yield node
    for child in node.children:
        yield from walk(child)


def test_tree_is_schema_valid():
    report = validate_root(build_tree([ROW, SECOND], bound_key=ROW["key"]))
    assert report.ok is True, report.message


def test_empty_tree_is_schema_valid():
    assert validate_root(build_tree([], bound_key=None)).ok is True


def test_panel_lists_every_target():
    tree = build_tree([ROW, SECOND], bound_key=None)
    text = " ".join(str(node.props.get("value")) for node in walk(tree) if node.component == "Text")

    assert ROW["key"] in text
    assert SECOND["key"] in text


def test_cards_use_the_target_name_as_title():
    titles = [node.props["title"] for node in walk(build_tree([ROW], bound_key=None)) if node.component == "Card"]
    assert titles == ["prod-api"]


def test_buttons_carry_the_target_key():
    events = [
        node.events["ui.click"]
        for node in walk(build_tree([ROW], bound_key=None))
        if node.component == "Button"
    ]

    assert {"id": ACTION_BIND, "args": {"key": ROW["key"]}} in events
    assert {"id": ACTION_FORGET, "args": {"key": ROW["key"]}} in events
    assert any(item["id"] == ACTION_REFRESH for item in events)


def test_empty_state_explains_what_to_do():
    text = " ".join(str(node.props.get("value")) for node in walk(build_tree([], bound_key=None)) if node.component == "Text")
    assert "remote_connect" in text


def test_bound_target_is_marked():
    tree = build_tree([ROW, SECOND], bound_key=SECOND["key"])
    tags = [node.props["children"] for node in walk(tree) if node.component == "Tag"]
    summary = [node.props["value"] for node in walk(tree) if node.component == "Text"][0]

    assert tags == ["bound in another session", "bound"]
    assert SECOND["key"] in summary["en"]


def test_observed_target_is_marked():
    tags = [node.props["children"] for node in walk(build_tree([SECOND], bound_key=None)) if node.component == "Tag"]
    assert tags == ["observed"]


def test_unknown_status_has_no_badge():
    row = dict(ROW, status="stale")
    assert [node for node in walk(build_tree([row], bound_key=None)) if node.component == "Tag"] == []


def test_missing_status_defaults_to_observed():
    row = dict(ROW, status="")
    tags = [node.props["children"] for node in walk(build_tree([row], bound_key=None)) if node.component == "Tag"]
    assert tags == ["observed"]


def test_badge_text_is_a_plain_string():
    """``Tag.children`` is TEXT in the component schema, never a localised dict."""

    for node in walk(build_tree([ROW, SECOND], bound_key=SECOND["key"])):
        if node.component == "Tag":
            assert isinstance(node.props["children"], str)


def test_summary_reports_the_count():
    summary = [node.props["value"] for node in walk(build_tree([ROW, SECOND], bound_key=None)) if node.component == "Text"][0]
    assert summary["en"].startswith("2 target")
    assert summary["zh"].startswith("共 2")
