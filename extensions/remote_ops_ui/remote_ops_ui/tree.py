# coding: utf-8
"""The render tree shown inside Settings.

The tree is deliberately plain: one panel, one card per target, two buttons.
Every value the user reads comes from the inventory, so the panel never claims a
target exists that ``remote_ops`` does not know about.
"""

from __future__ import annotations

from typing import Any

from jiuwenswarm.extensions_v2.webui.models import RenderNode

#: Action ids used by the buttons and accepted by the handler.
ACTION_BIND = "bind"
ACTION_FORGET = "forget"
ACTION_REFRESH = "refresh"

#: Localised labels. The frontend picks the language of the page.
L_EMPTY = {"zh": "还没有记录任何远程目标。先用 remote_connect 连接一台主机。", "en": "No remote targets yet. Connect a host with remote_connect first."}
L_SUMMARY = {"zh": "共 {count} 个目标，本会话绑定：{bound}", "en": "{count} target(s). This session: {bound}"}
L_NONE = {"zh": "未绑定", "en": "not bound"}
L_BIND = {"zh": "在本会话使用", "en": "Use in this session"}
L_FORGET = {"zh": "删除", "en": "Forget"}
L_REFRESH = {"zh": "刷新", "en": "Refresh"}
#: Badge text. ``Tag.children`` is a plain string in the web UI schema, so the
#: badge is not localised; the surrounding Text nodes carry both languages.
L_BOUND = "bound"
L_OBSERVED = "observed"
L_BOUND_ELSEWHERE = "bound in another session"


def _text(value: dict[str, str], *, strong: bool = False, kind: str | None = None) -> RenderNode:
    """Build a Text node."""
    props: dict[str, Any] = {"value": value}
    if strong:
        props["strong"] = True
    if kind:
        props["type"] = kind
    return RenderNode("Text", props)


def _button(label: dict[str, str], action: str, args: dict[str, Any], *, danger: bool = False) -> RenderNode:
    """Build a Button that reports one action back to the handler."""
    props: dict[str, Any] = {"value": label, "size": "small"}
    if danger:
        props["danger"] = True
    else:
        props["type"] = "primary"
    return RenderNode(
        "Button",
        props,
        events={"ui.click": {"id": action, "args": dict(args)}},
    )


def badge_for(*, bound: bool, status: str) -> str | None:
    """Return the badge text for one target, or ``None`` when there is nothing to say.

    ``bound`` means "bound in the session that is looking at this panel". A row
    that is stored as bound but is not this session's binding is reported as
    bound elsewhere, which is what the user needs to understand before clicking
    "Use in this session".
    """
    if bound:
        return L_BOUND
    if status == "bound":
        return L_BOUND_ELSEWHERE
    if status == "observed":
        return L_OBSERVED
    return None


def target_card(row: dict[str, Any], *, bound: bool) -> RenderNode:
    """Build the card for one target."""
    key = str(row["key"])
    status = str(row.get("status") or "observed")
    badge = badge_for(bound=bound, status=status)
    details = (
        f"root: {row.get('remote_root') or '.'}  mode: {row.get('mode') or 'remote_only'}"
        f"  via: {row.get('via') or 'connect'}"
    )
    children = [
        RenderNode("Text", {"value": key, "code": True}),
        RenderNode("Text", {"value": details, "type": "secondary", "size": "small"}),
    ]
    if badge is not None:
        children.append(RenderNode("Tag", {"children": badge, "color": "success" if bound else "default"}))
    children.append(
        RenderNode(
            "Box",
            {"direction": "row", "gap": "sm"},
            children=(
                _button(L_BIND, ACTION_BIND, {"key": key}),
                _button(L_FORGET, ACTION_FORGET, {"key": key}, danger=True),
            ),
        )
    )
    title = str(row.get("name") or key)
    return RenderNode("Card", {"title": title, "size": "small"}, children=tuple(children))


def build_tree(
    rows: list[dict[str, Any]],
    *,
    bound_key: str | None,
    error: str | None = None,
) -> RenderNode:
    """Build the settings panel for the current inventory."""
    summary = L_SUMMARY["en"].format(count=len(rows), bound=bound_key or L_NONE["en"])
    summary_localised = {
        "zh": L_SUMMARY["zh"].format(count=len(rows), bound=bound_key or L_NONE["zh"]),
        "en": summary,
    }
    children: list[RenderNode] = [_text(summary_localised, strong=True)]
    if error:
        children.append(RenderNode("Text", {"value": error, "type": "danger", "size": "small"}))
    if not rows:
        children.append(_text(L_EMPTY, kind="secondary"))
    else:
        for row in rows:
            children.append(target_card(row, bound=row["key"] == bound_key))
    children.append(
        RenderNode(
            "Box",
            {"direction": "row", "gap": "sm"},
            children=(_button(L_REFRESH, ACTION_REFRESH, {}, danger=False),),
        )
    )
    return RenderNode("Panel", {"title": "Remote targets", "icon": "settings"}, children=tuple(children))
