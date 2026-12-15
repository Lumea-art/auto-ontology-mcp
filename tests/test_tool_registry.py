"""The RBAC table, the presets and the tool groups must name only tools the server registers.

A name in ROLE_TOOLS or READONLY_TOOLS without a matching tool is a hole: a write tool added later
under that name would open to that role at once (AOM-210).
"""

from __future__ import annotations

import pytest
from fastmcp import Client

from auto_ontology_mcp.security import READONLY_TOOLS, ROLE_TOOLS, UserGrant
from auto_ontology_mcp.server import TOOL_GROUPS, TOOL_PRESETS, build_server


@pytest.fixture()
async def registered(settings):
    async with Client(build_server(settings)) as client:
        return {t.name: t for t in await client.list_tools()}


async def test_role_and_preset_names_are_registered_tools(registered):
    names = set(registered)
    for role, tools in ROLE_TOOLS.items():
        assert set(tools) - {"*"} <= names, f"ROLE_TOOLS[{role!r}] names unknown tools: {sorted(set(tools) - {'*'} - names)}"
    assert READONLY_TOOLS <= names, f"READONLY_TOOLS names unknown tools: {sorted(READONLY_TOOLS - names)}"
    for preset, tools in TOOL_PRESETS.items():
        assert tools <= names, f"TOOL_PRESETS[{preset!r}] names unknown tools: {sorted(tools - names)}"


async def test_every_registered_tool_has_a_group(registered):
    assert set(registered) == set(TOOL_GROUPS), sorted(set(registered) ^ set(TOOL_GROUPS))


async def test_readonly_tools_carry_read_only_hint(registered):
    not_read_only = sorted(n for n in READONLY_TOOLS if not registered[n].annotations.read_only_hint)
    assert not not_read_only, f"READONLY_TOOLS without readOnlyHint: {not_read_only}"


def test_verify_source_authority_is_admin_only():
    for role in ROLE_TOOLS:
        allowed = UserGrant(username="u", role=role).allows_tool("verify_source_authority")
        assert allowed is (role == "admin"), role
    for preset in ("readonly", "answer", "analyst"):
        assert "verify_source_authority" not in TOOL_PRESETS[preset]
