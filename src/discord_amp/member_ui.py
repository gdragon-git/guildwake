"""Ephemeral Discord controls. Every click supplies fresh Discord identity/context."""
from dataclasses import asdict

from . import member_site as site
from . import update_targets as targets
from .model import Request, Fault
from .wire import rpc


_catalogs = {}
_game_states = {
    'ready': 'AMP reports the game running.',
    'stopped': 'AMP reports the game stopped.',
    'starting': 'AMP reports the game starting.',
    'stopping': 'AMP reports the game stopping.',
    'restarting': 'AMP reports the game restarting.',
    'maintenance': 'AMP maintenance is in progress.',
    'controller_stopped': 'AMP reports the instance controller stopped.',
    'no_activity': 'The host observer saw no game activity. AMP game state is unverified.',
}


def owner_plan(access,game='enshrouded'):
    software={'ark':'ARK: Survival Ascended Windows','zomboid':'Project Zomboid Linux'}.get(game,'Enshrouded Windows')
    plan = (f'Approve one attempt to install the latest {software} server release on the public branch for {targets.title(game)}. '
            'A newer release may arrive before AMP downloads it. The game must already be stopped. '
            'The host checks other activity and a matching recovery copy, then runs the configured AMP update. The game stays stopped.')
    if access != 'available':
        reason = {'instance_access_required':'AMP denied the service account access to this game instance.',
                  'permission_required':'The AMP service account needs Update Application for this instance.',
                  'disabled':'Host mutations are disabled.'}.get(access,'The host update capability could not be verified.')
        return plan+' '+reason
    return plan


def outcome(state,owner):
    messages = {'pending':'Waiting for the server owner to decide.', 'approved':'Approved. Checking the host.',
                'current':'The server already has the latest checked release.', 'updated':'The server update was verified.',
                'updating':'The update is in progress.', 'dispatching':'The host is checking the update outcome.',
                'declined':'The owner declined this update.', 'expired':'The request expired.',
                'joined':'This request was joined to another request for this server.',
                'uncertain':'The update outcome is unconfirmed. The owner can check it.',
                'simulated':'Dry run complete. One test receipt was recorded.'}
    blocked = {'instance_access_required':'AMP denied access to this game instance.',
               'permission_required':'The AMP service account lacks Update Application for this instance.',
               'backup_required':'A current, verified recovery copy is required.',
               'busy':'The host could not confirm the maintenance window was clear.',
               'game_active':'The game must be stopped before updating.',
               'disabled':'Host mutations are disabled.',
               'evidence_unavailable':'The host could not verify the release channel.'}
    if state in blocked:
        return ('Update blocked. '+blocked[state]) if owner else 'The update could not start. The owner can review it.'
    return messages.get(state,'Check the request again.')


def controls(client, socket_path, controller_uid, result, is_owner):
    import discord
    view=discord.ui.View(timeout=300)

    game=result.get('game',targets.PRIMARY)
    context={'game':game,'view':result['job']} if game!=targets.PRIMARY else {}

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
                return await rpc(socket_path,{'operation':'members','request':{**asdict(req),'roles':roles},'verb':action,'ref':key,**context},controller_uid)
            try:
                if verb=='game_view':
                    from .member_catalog import Catalog
                    if ref not in _catalogs:
                        _catalogs[ref]=Catalog(ref)
                    evidence=await _catalogs[ref].get()
                    page=await rpc(socket_path,{'operation':verb,'request':{**asdict(req),'roles':roles},
                                   'game':ref,'catalog':evidence},controller_uid)
                    owner=req.user==site.owner()
                    builds=page['member']['builds'] or {}
                    availability=('A server update is available.' if builds.get('candidate') else
                                  'The server matches the latest checked release.' if builds.get('catalog_build') else
                                  'The latest release could not be verified.')
                    status = _game_states.get(page['state'], 'AMP game state is unverified.')
                    text = f'{targets.title(ref)} | {status} {availability}'
                    if owner and builds.get('candidate'):
                        text+=f'\nInstalled {builds["installed"]}. Latest checked {builds["candidate"]}. '+owner_plan(page.get('access'),ref)
                    await interaction.edit_original_response(content=text,view=controls(client,socket_path,controller_uid,page,owner))
                    return
                if verb=='latest_decision':
                    from .member_catalog import Catalog
                    evidence = await Catalog(None if game==targets.PRIMARY else game).get()
                    reply = await rpc(socket_path,{'operation':verb,'request':{**asdict(req),'roles':roles},
                                      'status':result['job'],'ref':ref,'catalog':evidence,**({'game':game} if context else {})},controller_uid)
                else:
                    reply=await call(verb,ref)
                if reply.get('notify'):
                    key=reply['item']['id']
                    try:
                        target=await client.fetch_user(int(site.owner()))
                        if str(target.id)!=site.owner() or target.bot:
                            raise ValueError('owner_destination')
                        await target.send(f'An update was requested for {targets.title(game)}. Open /server status, select that server if needed, then **Update requests**.',allowed_mentions=discord.AllowedMentions.none(),nonce=key.replace('-','')[:24])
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
                      'unqualified_update':'Open a fresh status to review the latest release.'}.get(getattr(exc,'code',''),'The request could not be confirmed. Use Update requests to check its outcome.')
                await interaction.edit_original_response(content=text,view=None)
        item.callback=clicked
        return item

    def request_view(reply,owner):
        next_view=discord.ui.View(timeout=300)
        if 'items' in reply:
            rows=reply['items']
            lines=['Update requests' if rows else 'No update requests to show.']
            for row in rows:
                title='Dry run' if row['candidate']=='simulation' else 'Server update'
                lines.append(f'{title} | {outcome(row["state"],owner)} | {row["id"][:8]}')
                next_view.add_item(button(f'{title} | {row["id"][:8]}','lookup',row['id']))
            if reply.get('next'):
                next_view.add_item(button('More requests','list',reply['next']))
            return next_view,'\n'.join(lines)
        row=reply['item']
        dry=row['candidate']=='simulation'
        lines=[f'{targets.title(game)} | {"Dry run" if dry else "Server update"}',outcome(row['state'],owner)]
        if dry:
            lines.append('Approving this dry run records one test receipt. The game stays as it is.')
        elif owner and row['state']=='pending':
            lines.append(owner_plan(result.get('access'),game))
        if owner and row['notice']!='none':
            notice={'sent':'delivered','failed':'unavailable','attempted':'delivery unconfirmed','uncertain':'delivery unconfirmed'}
            lines.append(f'Owner notification: {notice.get(row["notice"],"unverified")}.')
        if row['state']=='pending':
            if owner:
                if dry:
                    next_view.add_item(button('Approve dry run','approve',row['id']))
                elif result.get('access')=='available':
                    next_view.add_item(button('Approve and run','latest_decision',row['id']))
                next_view.add_item(button('Decline','decline',row['id']))
        lines.append('To check later, open /server status and select Update requests.')
        return next_view,'\n'.join(lines)

    sample=result.get('member') or {}
    b=sample.get('builds')
    if b and b['candidate']:
        if is_owner and result.get('access')=='available':
            view.add_item(button('Approve and run','latest_decision'))
        else:
            view.add_item(button('Review update' if is_owner else 'Request update','request','latest'))
    view.add_item(button('Update requests','list'))
    if game==targets.PRIMARY:
        for key, entry in site.update_instances().items():
            view.add_item(button(entry[0],'game_view',key))
    if is_owner and game==targets.PRIMARY:
        view.add_item(button('Preview dry run','preview'))
    return view
