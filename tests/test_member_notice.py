import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from profile_fixture import APPLICATION, CHANNEL, GUILD, OWNER, ROLE
from discord_amp.member_ui import controls

try:
    import discord
except ImportError:
    discord = None


@unittest.skipUnless(discord, 'discord.py optional gateway dependency')
class NoticeTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, error=None, created=True):
        member = MagicMock(spec=discord.Member)
        member.id = 123456789012345678
        member.roles = [SimpleNamespace(id=int(ROLE))]
        interaction = SimpleNamespace(id=123456789012345680, user=member, guild_id=int(GUILD),
            channel_id=int(CHANNEL), application_id=int(APPLICATION),
            response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock())
        recipient = SimpleNamespace(id=int(OWNER), bot=False, send=AsyncMock(side_effect=error))
        client = SimpleNamespace(fetch_user=AsyncMock(return_value=recipient))
        request_id = '00000000-0000-4444-aaaa-111111111111'
        row = dict(id=request_id,installed='100',candidate='101',seen=1,expires=9999,
                   state='pending',notice='attempted',source='manifest',published=1)
        calls = []
        async def rpc(path, message, uid):
            calls.append(message['verb'])
            return {'notify':created,'item':row}
        with patch('discord_amp.member_ui.rpc',rpc):
            view = controls(client,'unused',1,{'member':{'builds':{'installed':100,'candidate':101}}},False)
            await view.children[0].callback(interaction)
        interaction.edit_original_response.assert_awaited_once()
        if created:
            self.assertEqual(recipient.send.await_args.kwargs['nonce'],request_id.replace('-','')[:24])
        else:
            recipient.send.assert_not_awaited()
        return calls

    async def test_receipt_and_duplicate(self):
        self.assertEqual(await self.exercise(),['request','notice_sent'])
        self.assertEqual(await self.exercise(created=False),['request'])

    async def test_lost_notification_receipt(self):
        self.assertEqual(await self.exercise(OSError('connection dropped')),['request','notice_uncertain'])

    async def test_blocked_dm(self):
        error = discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'), 'blocked')
        self.assertEqual(await self.exercise(error),['request','notice_failed'])
