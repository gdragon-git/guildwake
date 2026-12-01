from .config import current
import os

def owner(): return current().owner
def host(): return current().host
def title(): return 'Enshrouded'
def root(): return current().instances[current().selected][1]
def sibling():
    name = os.environ.get('GUILDWAKE_DISPLAY_SIBLING', '')
    profile = current()
    if name in profile.instances and name not in (profile.selected, profile.management):
        return name
    return ''
def sibling_title(): return sibling() or 'Sibling'

def use_catalog(): return os.environ.get('GUILDWAKE_STEAM_CATALOG') == '1'
