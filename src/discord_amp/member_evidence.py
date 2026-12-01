"""Read-only projections. No observation in this module authorizes a game action."""
import os
import re
import stat
import time
from pathlib import Path

from .model import Fault


def recipe_matches(root,game):
    import json
    from .update_targets import RECIPES
    # A changed release branch or optional launcher requires a new qualification.
    recipe=RECIPES[game]
    p=Path(root)/'GenericModule.kvp'
    if p.resolve(strict=True)!=p or p.stat().st_size>2**20:
        return False
    cfg=dict(line.split('=',1) for line in p.read_text().splitlines() if '=' in line)
    options=json.loads(cfg['App.AppSettings'])
    if game=='ark' and options.get('ServerExecutable')!='ArkAscendedServer':
        return False
    if game=='zomboid' and (options.get('EnableBeta')!='false' or options.get('BetaBranch')):
        return False
    stages=[stage for stage in json.loads(cfg['App.UpdateSources']) if stage['UpdateSource']==4
            and (not stage.get('UpdateSourceConditionSetting') or
                 options.get(stage['UpdateSourceConditionSetting'])==stage['UpdateSourceConditionValue'])]
    if len(stages)!=1:
        return False
    stage=stages[0]
    return (stage['UpdateSourceData']==recipe.app and stage['UpdateSourceVersion'] in (None,'','public')
            and stage['ForceDownloadPlatform']==(1 if game=='ark' else 0))


def steam_builds(root, game='enshrouded'):
    """Read the known Windows dedicated-server manifest without following links."""
    from .update_targets import RECIPES
    recipe=RECIPES.get(game)
    if recipe:
        try:
            if not recipe_matches(root,game):return None
        except (OSError,ValueError,KeyError,TypeError):
            return None
    directory=recipe.directory if recipe else 'enshrouded'
    app=recipe.app if recipe else '2278520'
    parts=(Path(root)/directory/app/'steamapps'/f'appmanifest_{app}.acf').parts
    fd = os.open('/', os.O_DIRECTORY)
    try:
        for part in parts[1:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file, 'rb') as stream:
            before = os.fstat(file)
            if not stat.S_ISREG(before.st_mode) or before.st_size > 32768:
                return None
            data = stream.read(32769).decode('utf8')
            after = os.fstat(file)
            if before.st_mtime_ns != after.st_mtime_ns or len(data.encode()) != before.st_size:
                return None
        return parse_manifest(data, int(before.st_mtime), int(time.time()),game)
    except (OSError, UnicodeError, ValueError):
        return None
    finally:
        os.close(fd)


def parse_manifest(data, modified, now, game='enshrouded'):
    # Accept only the ordinary public branch of this specific Windows server depot.
    # Unsupported branch overrides or incomplete installations stay unknown.
    from .update_targets import RECIPES
    recipe=RECIPES.get(game)
    if any(v.lower() not in ('','public') for v in re.findall(r'"(?:betakey|BetaName)"\s*"([^"]*)"',data,re.I)) or re.search(r'"betapassword"\s*"[^"]+"',data,re.I):
        return None
    depot_block=re.search(r'"InstalledDepots"\s*\{((?:\s*"[0-9]+"\s*\{[^{}]*\})+)\s*\}',data)
    present=set(re.findall(r'"([0-9]+)"\s*\{',depot_block[1])) if depot_block else set()
    if not set(recipe.depots if recipe else ('2278521',)).issubset(present):
        return None
    def field(key):
        values = re.findall(r'^\s*"' + key + r'"\s*"([0-9]{1,16})"\s*$', data, re.M | re.I)
        return int(values[0]) if len(values) == 1 else None
    app, flags, build, target = (field(k) for k in ('appid', 'StateFlags', 'buildid', 'TargetBuildID'))
    if app != (int(recipe.app) if recipe else 2278520) or not build or flags is None or flags & 4 == 0:
        return None
    if recipe and flags not in (4,6):
        return None
    # File age matters for a pending signal. An unchanged installed ID can be
    # read on demand but says nothing about the newest build on Steam.
    pending = bool(flags & 2 and target and target > build and 0 <= now - modified <= 300)
    return {'installed': build, 'candidate': target if pending else None, 'source_at': modified}


def validate_sample(s):
    if (not isinstance(s, dict) or set(s) != {'at','sibling','maintenance','builds','players','amp_state'}
            or type(s['at']) is not int or not 0 <= time.time() - s['at'] <= 10
            or (s['players'] is not None and (type(s['players']) is not int or not 0 <= s['players'] <= 10000))
            or s['amp_state'] not in ('ready','stopped','unknown')
            or s['sibling'] not in ('activity','idle','unknown','hidden')
            or s['maintenance'] not in ('active','clear','unknown')):
        raise Fault('broker_rejected')
    b = s['builds']
    if b is not None:
        if (not isinstance(b, dict) or set(b) != {'installed','candidate','source_at'}
                or type(b['installed']) is not int or not 0 < b['installed'] < 10**16
                or type(b['source_at']) is not int or b['source_at'] < 0
                or (b['candidate'] is not None and (type(b['candidate']) is not int
                    or not b['installed'] < b['candidate'] < 10**16
                    or not 0 <= time.time() - b['source_at'] <= 300))):
            raise Fault('broker_rejected')
    return s


def describe(result, name, sibling, owner=False):
    status = result.get('status', {})
    if status.get('amp_available') is not True:
        return f'{name}: status unavailable. Host and game state are unknown. Try /server status again.'
    sample = result.get('member')
    state = status.get('state', result.get('code', 'unknown'))
    if not sample:
        return f'{name}: AMP reports {state}. Host: reachable. Authenticated AMP: available. LAN and occupancy unverified. Try /server status again.'
    responding = sample['lan'] is True
    if responding and state == sample['amp_state'] == 'ready':
        headline = f'{name} is responding on the LAN.'
        next_step = f'Look for {name} in the Enshrouded server browser.'
    elif state in ('stopped','controller_stopped') and not responding and sample['amp_state'] != 'ready':
        headline = f'{name}: AMP reports the {"controller" if state == "controller_stopped" else "game"} stopped.'
        next_step = 'Use /game start if you want to play.'
    else:
        headline = f'{name}: readiness unverified (AMP: {state}).'
        next_step = 'Try /server status again.'
    count = sample['players'] if state == sample['amp_state'] == 'ready' else None
    players = 'unverified' if count is None else f'{count} reported by AMP'
    lines = [headline, f'Host: reachable. Authenticated AMP: available. Controller: {"running" if status.get("controller") else "stopped"}. Game: {state}.',
             f'LAN query: {"responding" if responding else "unverified"}. Connected players: {players}. Checked <t:{sample["at"]}:R>.']
    if sample['sibling'] != 'hidden':
        activity = {'activity':'game activity observed', 'idle':'no game activity observed', 'unknown':'activity unverified'}[sample['sibling']]
        lines.append(f'{sibling}: {activity} (host observer). Connected players: unverified.')
    lines.append(f'Maintenance (host observer): {sample["maintenance"]}.')
    b = sample['builds']
    if not owner:
        if b and b['candidate']:
            lines.append('A server update is available. If you have trouble joining, you can request an update.')
        elif b and b.get('catalog_build') == b['installed']:
            lines.append('The server matches the latest checked release.')
        else:
            lines.append('Game update status unverified.')
    elif b and 'catalog_build' in b:
        lines.append(f'Windows dedicated server, public branch: installed {b["installed"]}, SteamCMD mirror {b["catalog_build"]} (checked <t:{b["source_at"]}:R>, published <t:{b["published"]}:R>).')
    elif b and b['candidate']:
        lines.append(f'Steam lists a pending dedicated-server build: {b["installed"]} to {b["candidate"]} (public branch, <t:{b["source_at"]}:R>).')
    elif b:
        lines.append(f'Installed Steam build: {b["installed"]}. Latest available build unverified.')
    else:
        lines.append('Game update status unverified.')
    return '\n'.join([*lines,next_step])
