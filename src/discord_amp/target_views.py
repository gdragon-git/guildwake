"""Read-only, expiring server-specific Discord views."""
from . import member_site, update_targets as targets
from . import game_status
from .member_catalog import compare
from .model import Fault
from .wire import http_request


async def open_view(control, req, game, catalog):
    req.authorize()
    if req.action!='status':
        raise Fault('not_authorized')
    targets.binding(game)
    info=await http_request(control.broker.path,control.broker.token,'/v2/game-facts',
                            {'game':game,'access':req.user==member_site.owner()})
    if info.get('game')!=game:raise Fault('broker_rejected')
    state = game_status.view_state(info, game)
    now=int(control.store.clock())
    builds=compare(info['builds'],targets.catalogue(game,catalog) if catalog else None,now)
    with control.store.transaction():
        db=control.store.db
        db.execute('DELETE FROM game_views WHERE stamp<?',(now-300,))
        db.execute('INSERT OR IGNORE INTO game_views VALUES(?,?,?,?,?,?)',
                   (req.id,game,req.user,now,(builds or {}).get('installed'),(builds or {}).get('candidate')))
        view=read(control,req,req.id,game)
    return {'job':req.id,'game':game,'access':info.get('access'),'state':state,
            'member':{'builds':builds},'candidate':view[2]}


def read(control,req,key,game):
    row=control.store.db.execute('SELECT stamp,installed,candidate FROM game_views WHERE id=? AND game=? AND actor=?',
                                 (key,game,req.user)).fetchone()
    if not row or not 0<=control.store.clock()-row[0]<300:
        raise Fault('request_expired')
    return row
