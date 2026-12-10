# coding: utf-8
"""Remote project instructions published into the system prompt."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fakes import FakeFactory
from support import SESSION_ID, bind_session

from remote_ops.core.inventory import Inventory
from remote_ops.core.service import RemoteOpsService, set_service
from remote_ops.rails.remote_context_rail import CANDIDATES, MAX_CHARS, SECTION_NAME, RemoteContextRail


class FakeBuilder:
    """Records prompt sections like the real builder does."""

    def __init__(self) -> None:
        self.sections: dict[str, object] = {}

    def add_section(self, section) -> None:
        self.sections[section.name] = section

    def remove_section(self, name: str) -> None:
        self.sections.pop(name, None)


def make_ctx(session_id: str = SESSION_ID):
    return SimpleNamespace(
        inputs=SimpleNamespace(),
        extra={},
        session=SimpleNamespace(get_session_id=lambda: session_id),
    )


def install(rail: RemoteContextRail) -> None:
    rail.init(SimpleNamespace(system_prompt_builder=FakeBuilder()))


def builder_of(rail: RemoteContextRail) -> FakeBuilder:
    return rail._builder


def pump(rail: RemoteContextRail, ctx=None) -> None:
    asyncio.run(rail.before_model_call(ctx or make_ctx()))


def test_agent_md_is_published(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/agent.md": "run tests with pytest\n"})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    section = builder_of(context_rail).sections[SECTION_NAME]
    assert "run tests with pytest" in section.content["en"]
    assert "/srv/app/agent.md" in section.content["en"]
    assert "deploy@10.0.0.5:22" in section.content["en"]


def test_candidate_order_is_respected(state_dir):
    rail, _, _ = bind_session(
        state_dir,
        files={
            "/srv/app/agent.md": "from agent\n",
            "/srv/app/AGENTS.md": "from AGENTS\n",
            "/srv/app/claude.md": "from claude\n",
        },
    )
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    text = builder_of(context_rail).sections[SECTION_NAME].content["en"]
    assert "from agent" in text
    assert "from AGENTS" not in text


def test_agents_md_is_published_when_agent_md_is_absent(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/AGENTS.md": "team conventions\n"})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    assert "team conventions" in builder_of(context_rail).sections[SECTION_NAME].content["en"]


def test_claude_md_is_the_last_candidate(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/claude.md": "claude notes\n"})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    assert "claude notes" in builder_of(context_rail).sections[SECTION_NAME].content["en"]


def test_all_candidates_are_checked(state_dir):
    assert CANDIDATES == ("agent.md", "AGENTS.md", "claude.md")


def test_no_section_without_an_instruction_file(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/README.md": "x"})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    assert SECTION_NAME not in builder_of(context_rail).sections


def test_section_is_removed_when_the_session_is_unbound(state_dir):
    rail, _, service = bind_session(state_dir, files={"/srv/app/agent.md": "rules\n"})
    context_rail = RemoteContextRail()
    install(context_rail)
    pump(context_rail)
    assert SECTION_NAME in builder_of(context_rail).sections

    service.inventory.unbind(SESSION_ID)
    pump(context_rail)

    assert SECTION_NAME not in builder_of(context_rail).sections


def test_content_is_cached_between_calls(state_dir):
    rail, factory, _ = bind_session(state_dir, files={"/srv/app/agent.md": "rules\n"})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)
    pump(context_rail)

    assert factory.last.read_calls == 1


def test_cache_is_invalidated_when_the_file_changes(state_dir):
    rail, factory, _ = bind_session(state_dir, files={"/srv/app/agent.md": "short\n"})
    context_rail = RemoteContextRail()
    install(context_rail)
    pump(context_rail)

    factory.last.fs.put("/srv/app/agent.md", "a much longer instruction file\n")
    pump(context_rail)

    text = builder_of(context_rail).sections[SECTION_NAME].content["en"]
    assert "a much longer instruction file" in text
    assert factory.last.read_calls == 2


def test_long_instruction_files_are_truncated(state_dir):
    body = "x" * (MAX_CHARS + 500)
    rail, _, _ = bind_session(state_dir, files={"/srv/app/agent.md": body})
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    text = builder_of(context_rail).sections[SECTION_NAME].content["en"]
    assert len(text) < MAX_CHARS + 400


def test_uninit_removes_the_section(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/agent.md": "rules\n"})
    context_rail = RemoteContextRail()
    install(context_rail)
    pump(context_rail)

    context_rail.uninit(None)

    assert builder_of(context_rail) is None


def test_a_missing_builder_is_tolerated(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/agent.md": "rules\n"})
    context_rail = RemoteContextRail()
    context_rail.init(SimpleNamespace())

    pump(context_rail)

    assert context_rail._builder is None


def test_an_unavailable_service_is_tolerated(state_dir):
    set_service(RemoteOpsService(inventory=Inventory().load(), transport_factory=FakeFactory()))
    context_rail = RemoteContextRail()
    install(context_rail)

    pump(context_rail)

    assert SECTION_NAME not in builder_of(context_rail).sections
