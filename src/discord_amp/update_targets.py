"""Fixed managed-game recipes and validated deployment bindings."""
from dataclasses import dataclass

from . import member_site
from .model import Fault

PRIMARY = 'enshrouded'


@dataclass(frozen=True)
class Recipe:
    app: str
    directory: str
    platform: str
    depots: tuple
    world: str


RECIPES = {
    'ark': Recipe('2430930', 'ark-sa', 'windows', ('2430931', '1004'), 'ark-sa/2430930/ShooterGame/Saved'),
    'zomboid': Recipe('380870', 'project-zomboid', 'linux', ('380871', '380873'), 'project-zomboid/380870/Zomboid'),
}


def binding(game):
    if not isinstance(game,str) or game not in RECIPES or game not in member_site.update_instances():
        raise Fault('unsupported_command')
    return member_site.update_instances()[game]


def title(game):
    return member_site.title() if game==PRIMARY else binding(game)[0]


def route(game):
    return '/API/ADSModule/Servers/'+binding(game)[1][:8]


def catalogue(game, data):
    if not isinstance(data,dict) or set(data)!={'game','build','checked','published'} or data['game']!=game:
        raise Fault('request_expired')
    return {k:v for k,v in data.items() if k!='game'}
