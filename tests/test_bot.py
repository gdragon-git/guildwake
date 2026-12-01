import profile_fixture
"""Real discord.py command construction, with no login/sync/Gateway connection."""
from contextlib import closing
import unittest
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
try:
    import discord
except ImportError:
    discord = None
from profile_fixture import GUILD, OWNER, ROLE, CHANNEL, APPLICATION


@unittest.skipUnless(discord, 'Install pinned Discord extra for frontend contract checks')
class BotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from discord_amp.bot import build_client
        self.client = build_client('unused-test-token', 'unused-test-socket', 123)
    async def asyncTearDown(self):
        await self.client.close()
    def interaction(self, user=OWNER, roles=(), guild=GUILD):
        member = MagicMock(spec=discord.Member)
        member.id = int(user)
        member.roles = [SimpleNamespace(id=int(role)) for role in roles]
        return SimpleNamespace(id=1561200000000000000, user=member, guild_id=int(guild),
            channel_id=int(CHANNEL), application_id=int(APPLICATION),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()), edit_original_response=AsyncMock())
    def command(self):
        return self.client.tree.get_command('server', guild=discord.Object(id=int(GUILD))).get_command('status')
    async def test_exact_three_guild_commands_no_privileged_intents(self):
        groups=self.client.tree.get_commands(guild=discord.Object(id=int(GUILD)))
        self.assertEqual({(g.name,c.name) for g in groups for c in g.commands},
                         {('server','status'),('server','wake'),('game','start')})
        self.assertEqual(self.client.tree.get_commands(),[])
        self.assertFalse(self.client.intents.members)
        self.assertFalse(self.client.intents.message_content)
        self.assertFalse(self.client.intents.presences)
        self.assertEqual([x.value for x in self.command().parameters[0].choices],['gameserver'])
    async def test_role_context_is_forwarded_and_response_private(self):
        interaction=self.interaction('123456789123456789',(ROLE,))
        with patch('discord_amp.bot.rpc',AsyncMock(return_value={'job':str(uuid.uuid4()),'code':'ready','status':{'amp_available':True}})) as call:
            await self.command().callback(interaction,'gameserver')
            interaction.response.defer.assert_awaited_once_with(ephemeral=True,thinking=True)
            self.assertEqual(call.call_args.args[1]['request']['roles'],[ROLE])
            interaction.edit_original_response.assert_awaited_once()
            text=interaction.edit_original_response.call_args.kwargs['content']
            self.assertIn('Host: reachable',text)
            self.assertIn('Authenticated AMP: available',text)
    async def test_wrong_channel_denied_before_rpc(self):
        interaction=self.interaction(); interaction.channel_id=123456789123456789
        with patch('discord_amp.bot.rpc',AsyncMock()) as call:
            await self.command().callback(interaction,'gameserver')
            call.assert_not_awaited()
            self.assertTrue(interaction.response.send_message.call_args.kwargs['ephemeral'])
    async def test_unknown_membership_denied(self):
        interaction=self.interaction('123456789123456789')
        with patch('discord_amp.bot.rpc',AsyncMock()) as call:
            await self.command().callback(interaction,'gameserver')
            call.assert_not_awaited()

    async def test_named_game_button_uses_amp_status_for_both_roles(self):
        from discord_amp import member_requests, member_ui, services
        from discord_amp.store import Store
        from tempfile import TemporaryDirectory

        binding = {"ark": ("Example ARK", str(uuid.UUID(int=1)), "/fixture/ark")}
        parent = {"job": str(uuid.uuid4())}
        with TemporaryDirectory() as path, closing(Store(path)) as store:
            member_requests.setup(store)
            control = SimpleNamespace(store=store, broker=SimpleNamespace(path="fixture", token="fixture"))

            async def dispatch(socket_path, message, uid):
                return await services.controller_handler(control, message)

            for owner, state, label in ((False, "ready", "running"), (True, "stopped", "stopped")):
                interaction = self.interaction(OWNER if owner else "123456789123456789", () if owner else (ROLE,))
                interaction.id += int(owner)
                response = {"game": "ark", "state": state, "state_at": int(time.time()), "builds": None}
                api = AsyncMock(return_value=response | ({"access": "permission_required"} if owner else {}))
                with (patch("discord_amp.member_site.update_instances", return_value=binding),
                      patch("discord_amp.member_ui.rpc", side_effect=dispatch),
                      patch("discord_amp.target_views.http_request", api),
                      patch("discord_amp.member_catalog.Catalog.get", AsyncMock(return_value=None))):
                    view = member_ui.controls(self.client, "fixture", 123, parent, owner)
                    button = next(item for item in view.children if item.label == "Example ARK")
                    await button.callback(interaction)
                api.assert_awaited_once_with("fixture", "fixture", "/v2/game-facts", {"game": "ark", "access": owner})
                interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
                result = interaction.edit_original_response.call_args.kwargs
                self.assertIn(f"AMP reports the game {label}.", result["content"])
                self.assertIn("Update requests", [item.label for item in result["view"].children])


if __name__=='__main__': unittest.main()
