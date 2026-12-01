"""Ephemeral Discord controls. Every click supplies fresh Discord identity/context."""
from dataclasses import asdict

from . import member_site as site
from .model import Request, Fault
from .wire import rpc


def controls(client, socket_path, controller_uid, result, is_owner):
    import discord
    view=discord.ui.View(timeout=300)

    def button(label,verb,ref=''):
        item=discord.ui.Button(label=label,style=discord.ButtonStyle.secondary)
        async def clicked(interaction):
            roles=[str(r.id) for r in interaction.user.roles] if isinstance(interaction.user,discord.Member) else []
            req=Request(str(interaction.id),str(interaction.user.id),str(interaction.guild_id),
                        str(interaction.channel_id),str(interaction.application_id),tuple(roles),'status',site.host())
            try:
                req.authorize()
            except Fault:
                await interaction.response.send_message('This action is unavailable here.',ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True,thinking=True)
            async def call(action,key):
                return await rpc(socket_path,{'operation':'members','request':{**asdict(req),'roles':roles},'verb':action,'ref':key},controller_uid)
            try:
                reply=await call(verb,ref)
                if reply.get('notify'):
                    key=reply['item']['id']
                    try:
                        target=await client.fetch_user(int(site.owner()))
                        if str(target.id)!=site.owner() or target.bot:
                            raise ValueError('owner_destination')
                        await target.send('A game update was requested. Open /server status in the configured server channel and select **Update requests**.',allowed_mentions=discord.AllowedMentions.none(),nonce=key.replace('-','')[:24])
                    except (discord.Forbidden,discord.NotFound,ValueError):
                        await call('notice_failed',key)
                    except (discord.DiscordException,OSError):
                        await call('notice_uncertain',key)
                    else:
                        await call('notice_sent',key)
                next_view,text=request_view(reply,req.user==site.owner())
                await interaction.edit_original_response(content=text,view=next_view)
            except (Fault,OSError,TimeoutError) as exc:
                text={'request_expired':'The evidence or decision expired. Run /server status again.',
                      'unqualified_update':'This updater cannot bind an approved build. Execution is disabled.'}.get(getattr(exc,'code',''),'The request could not be confirmed. Use Update requests to check its outcome.')
                await interaction.edit_original_response(content=text,view=None)
        item.callback=clicked
        return item

    def request_view(reply,owner):
        next_view=discord.ui.View(timeout=300)
        if 'items' in reply:
            rows=reply['items']
            lines=['Update requests' if rows else 'No update requests to show.']
            for row in rows:
                title='Dry run' if row['candidate']=='simulation' else f'Build {row["candidate"]}'
                lines.append(f'{title} | {row["state"]} | {row["id"][:8]}')
                next_view.add_item(button(f'{title} | {row["id"][:8]}','lookup',row['id']))
            if reply.get('next'):
                next_view.add_item(button('More requests','list',reply['next']))
            return next_view,'\n'.join(lines)
        row=reply['item']
        dry=row['candidate']=='simulation'
        lines=[f'{site.title()} | {"DRY RUN" if dry else "Update review"} | {row["state"]}',f'Request {row["id"]}']
        if dry:
            lines.append('Synthetic candidate on the test branch. Approving records one test receipt on the host. No game stop, backup, update or restart.')
        else:
            lines.append(f'Windows dedicated server, public branch. {"SteamCMD mirror build comparison" if row["source"]=="catalog" else "Steam manifest"}: build {row["installed"]} to {row["candidate"]}, observed <t:{row["seen"]}:R>. AMP cannot pin that build. Automatic execution is disabled.')
        if owner and row['notice']!='none':
            notice={'sent':'delivered','failed':'unavailable','attempted':'delivery unconfirmed','uncertain':'delivery unconfirmed'}
            lines.append(f'Owner notification: {notice.get(row["notice"],"unverified")}.')
        if row['source']=='catalog':
            lines.append(f'Catalogue branch publication: <t:{row["published"]}:f>.')
        if row['state']=='pending':
            lines.append(f'Decision expires <t:{row["expires"]}:R>.')
            if owner:
                if dry:
                    next_view.add_item(button('Approve dry run','approve',row['id']))
                next_view.add_item(button('Decline','decline',row['id']))
        lines.append('To check later, open /server status and select Update requests.')
        return next_view,'\n'.join(lines)

    sample=result.get('member') or {}
    b=sample.get('builds')
    if b and b['candidate']:
        view.add_item(button('Review update' if is_owner else 'Request update','request',f'{b["installed"]}/{b["candidate"]}'))
    view.add_item(button('Update requests','list'))
    if is_owner:
        view.add_item(button('Preview dry run','preview'))
    return view
