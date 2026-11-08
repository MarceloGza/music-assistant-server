"""Retained protocol ownership when a Universal Player clears its active protocol."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import MethodType, SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

from music_assistant.controllers.players import PlayerController
from music_assistant.providers.sync_group.player import SyncGroupPlayer
from tests.controllers.players.test_protocol_removal_unavailable import make_controller


async def test_removal_uses_retained_group_when_active_protocol_was_cleared() -> None:
    """A removal must reach the owning protocol, not Universal Player's base method."""
    controller, parent, protocol = make_controller(available=False)
    parent.active_output_protocol = None
    parent.supported_features = set()
    parent.group_members = ["child"]
    parent.linked_output_protocols = [
        SimpleNamespace(output_protocol_id=protocol.player_id, protocol_domain="sendspin")
    ]
    controller._translate_members_for_protocols = MethodType(
        PlayerController._translate_members_for_protocols, controller
    )
    controller._forward_protocol_set_members = MethodType(
        PlayerController._forward_protocol_set_members, controller
    )
    controller.mass = SimpleNamespace(
        config=SimpleNamespace(get_raw_player_config_value=lambda *_: None)
    )
    await controller._handle_set_members_with_protocols(parent, [], ["child"])
    protocol.set_members.assert_awaited_once_with(
        player_ids_to_add=None, player_ids_to_remove=["sendspin-child"]
    )


@pytest.mark.parametrize("case", ["nonmember", "ambiguous", "synced", "unsupported", "missing"])
async def test_uncertain_retained_ownership_never_dispatches(case: str) -> None:
    """Absent selection does not grant ownership of an unrelated or ambiguous protocol."""
    controller, parent, protocol = make_controller(available=False)
    parent.active_output_protocol = None
    parent.supported_features = set()
    parent.group_members = ["child"]
    parent.linked_output_protocols = [
        SimpleNamespace(output_protocol_id=protocol.player_id, protocol_domain="sendspin")
    ]
    if case == "nonmember":
        protocol.group_members = [protocol.player_id]
    elif case == "ambiguous":
        second = SimpleNamespace(
            player_id="second-parent",
            group_members=protocol.group_members,
            provider=protocol.provider,
            state=protocol.state,
            synced_to=None,
            set_members=AsyncMock(),
        )
        lookup = controller.get_player
        controller.get_player = lambda pid, *args, **kwargs: (
            second if pid == second.player_id else lookup(pid, *args, **kwargs)
        )
        parent.linked_output_protocols.append(
            SimpleNamespace(output_protocol_id=second.player_id, protocol_domain="sendspin")
        )
    elif case == "synced":
        protocol.synced_to = "unrelated-leader"
    elif case == "unsupported":
        protocol.state.supported_features = set()
    else:
        parent.linked_output_protocols[0].output_protocol_id = "missing"
    with pytest.raises(NotImplementedError, match="set_members needs"):
        await controller._handle_set_members_with_protocols(parent, [], ["child"])
    controller._forward_protocol_set_members.assert_not_awaited()
    protocol.set_members.assert_not_awaited()


async def test_retained_membership_does_not_choose_a_protocol_for_additions() -> None:
    """A historical removal route cannot admit a new join."""
    controller, parent, protocol = make_controller(available=False)
    parent.active_output_protocol = None
    parent.supported_features = set()
    parent.linked_output_protocols = [SimpleNamespace(output_protocol_id=protocol.player_id)]
    await controller._handle_set_members_with_protocols(parent, ["child"], [])
    controller._forward_protocol_set_members.assert_not_awaited()
    protocol.set_members.assert_not_awaited()


async def test_group_stop_completes_after_leader_selection_clears() -> None:
    """Actual group stop and dissolve retain removal routing after a stop update."""
    controller, parent, protocol = make_controller(available=True)
    parent.state.group_members = ["parent", "child"]
    parent.group_members = ["child"]
    parent.linked_output_protocols = [SimpleNamespace(output_protocol_id=protocol.player_id)]
    controller._translate_members_for_protocols = MethodType(
        PlayerController._translate_members_for_protocols, controller
    )
    controller._forward_protocol_set_members = MethodType(
        PlayerController._forward_protocol_set_members, controller
    )

    @asynccontextmanager
    async def inert_context(*_args: Any, **_kwargs: Any) -> AsyncIterator[None]:
        yield

    async def stopped(_player_id: str) -> None:
        parent.active_output_protocol = None

    async def admitted_removal(player: Any, *, player_ids_to_remove: list[str]) -> None:
        await controller._handle_set_members_with_protocols(player, [], player_ids_to_remove)

    controller._handle_cmd_stop = stopped
    controller._handle_set_members = admitted_removal
    controller.get_player_lock = inert_context
    controller.wait_for_player_update = inert_context
    controller.schedule_active_output_protocol_clear = lambda _player: None
    controller.mass = SimpleNamespace(
        config=SimpleNamespace(get_raw_player_config_value=lambda *_: None)
    )
    group = SimpleNamespace(
        sync_leader=parent,
        mass=SimpleNamespace(players=controller),
        _attr_powered=False,
        _cancel_idle_grace_timer=lambda: None,
        _cancel_reform_timer=lambda: None,
        _update_attributes=lambda: None,
        update_state=lambda: None,
    )
    group._protocol_group_leader = MethodType(SyncGroupPlayer._protocol_group_leader, group)
    group._dissolve_syncgroup = MethodType(SyncGroupPlayer._dissolve_syncgroup, group)
    await SyncGroupPlayer.stop(cast("SyncGroupPlayer", group))
    assert group.sync_leader is None
    protocol.set_members.assert_awaited_once_with(
        player_ids_to_add=None, player_ids_to_remove=["sendspin-child"]
    )
