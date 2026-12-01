import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import profile_fixture
from discord_amp import game_status
from discord_amp.amp import AMP
from discord_amp.config import current
from discord_amp.guard import Verdict
from discord_amp.model import Fault
from discord_amp.services import broker_http


class GameStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.instance = current().selected_id
        self.client = AMP("fixture")
        self.client.ads.read = Mock(return_value=[
            {"InstanceID": data[0], "Running": True} for data in current().instances.values()
        ])
        self.client.child.read = Mock()
        self.client.update_permission = Mock(side_effect=AssertionError("status read checked mutation access"))

    async def test_verified_states_and_stale_or_unknown_payloads(self):
        broker = SimpleNamespace(backend=self.client, observe=AsyncMock(return_value=Verdict()))
        for raw, expected in ((0, "stopped"), (20, "ready"), (40, "stopping"),
                              (75, "maintenance"), (999, "unverified"), (False, "unverified")):
            self.client.child.read.return_value = {"State": raw, "Metrics": {"does_not_leave_host": 1}}
            sample = await game_status.sample(broker, "enshrouded")
            self.assertEqual(set(sample), {"game", "state", "at"})
            self.assertEqual(game_status.validate(sample, "enshrouded"), expected)
        sample["at"] -= game_status.MAX_AGE + 1
        self.assertEqual(game_status.validate(sample, "enshrouded"), "unverified")
        with self.assertRaises(Fault):
            game_status.validate(sample, "ark")
        self.client.update_permission.assert_not_called()

    async def test_controller_offline_and_observer_only_have_distinct_results(self):
        for row in self.client.ads.read.return_value:
            if row["InstanceID"] == self.instance:
                row["Running"] = False
        broker = SimpleNamespace(backend=self.client, observe=AsyncMock(return_value=Verdict()))
        self.assertEqual((await game_status.sample(broker, "enshrouded"))["state"], "controller_stopped")
        self.client.child.read.assert_not_called()
        self.client.ads.read.side_effect = Fault("amp_authentication_failed")
        self.assertEqual((await game_status.sample(broker, "enshrouded"))["state"], "unverified")
        broker.observe.return_value = Verdict(state="clear", covered=True)
        self.assertEqual((await game_status.sample(broker, "enshrouded"))["state"], "no_activity")

    async def test_stock_game_facts_do_not_require_mutation_access(self):
        self.client.application_status = Mock(return_value="stopped")
        broker = SimpleNamespace(backend=self.client, observe=AsyncMock(return_value=Verdict()),
                                 enabled=lambda: False)
        binding = {"ark": ("Example ARK", self.instance, "/fixture/ark")}
        with (patch("discord_amp.member_site.update_instances", return_value=binding),
              patch("discord_amp.latest_host.facts", side_effect=Fault("observer_offline"))):
            async with await broker_http(broker, "fixture", port=0) as server:
                port = server.sockets[0].getsockname()[1]
                for owner in (False, True):
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    body = json.dumps({"game": "ark", "access": owner}).encode()
                    header = ("POST /v2/game-facts HTTP/1.1\r\n"
                              "Authorization: Bearer fixture\r\n"
                              f"X-Profile-SHA256: {current().fingerprint}\r\n"
                              "Content-Type: application/json\r\n"
                              f"Content-Length: {len(body)}\r\n\r\n")
                    writer.write(header.encode() + body)
                    await writer.drain()
                    response = await reader.read()
                    writer.close()
                    await writer.wait_closed()
                    headers, payload = response.split(b"\r\n\r\n", 1)
                    self.assertTrue(headers.startswith(b"HTTP/1.1 200 OK"))
                    facts = json.loads(payload)
                    self.assertEqual(game_status.view_state(facts, "ark"), "stopped")
                    self.assertIsNone(facts["builds"])
                    self.assertEqual(facts.get("access"), "disabled" if owner else None)
        self.client.update_permission.assert_not_called()

    def test_game_view_supports_legacy_and_rejects_stale_status(self):
        legacy = {"game": "ark", "state": "no game activity observed"}
        self.assertEqual(game_status.view_state(legacy, "ark"), "no_activity")
        self.assertEqual(game_status.view_state({**legacy, "state_at": int(time.time())}, "ark"), "no_activity")
        self.assertEqual(game_status.view_state(
            {"game": "ark", "state": "ready", "state_at": int(time.time()) - 30}, "ark"), "unverified")
        with self.assertRaises(Fault):
            game_status.view_state({"game": "ark", "state": [], "state_at": int(time.time())}, "ark")

    def test_read_only_permission_check_refreshes_an_expired_amp_session(self):
        client = AMP("fixture")
        client.child.login = Mock()
        client.child.call = Mock(side_effect=[Fault("amp_authentication_failed"), True])
        self.assertTrue(client.update_permission())
        self.assertEqual(client.child.login.call_count, 2)
        self.assertEqual(client.child.call.call_count, 2)
        for call in client.child.call.call_args_list:
            self.assertEqual(call.args, ("Core", "CurrentSessionHasPermission",
                                         {"PermissionNode": "Core.AppManagement.UpdateApplication"}))
