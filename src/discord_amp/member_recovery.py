"""Compare the selected stopped world's files with a qualified root-owned recovery copy."""
import hashlib
import os
from pathlib import Path
import stat

from . import member_site

RECOVERY = Path('/var/lib/guildwake-recovery/selected')
SAVE = 'enshrouded/2278520/savegame'
CONFIG = ('AMPConfig.conf', 'GenericModule.kvp', 'steamcmdplugin.kvp', 'enshrouded/2278520/enshrouded_server.json')


def fingerprint(root):
    root = Path(root)
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError('unexpected instance path')
    total = count = 0
    files = {}
    def digest(parent, leaf, key):
        nonlocal total, count
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            initial = os.fstat(fd)
            count += 1
            total += initial.st_size
            if not stat.S_ISREG(initial.st_mode) or count > 4096 or total > 512*1024*1024:
                raise ValueError('recovery size')
            h = hashlib.sha256()
            size = 0
            while chunk := stream.read(262144):
                size += len(chunk)
                if size > initial.st_size:
                    raise ValueError('changed')
                h.update(chunk)
            if size != initial.st_size or os.fstat(fd).st_mtime_ns != initial.st_mtime_ns:
                raise ValueError('changed')
            files[key] = h.hexdigest()
    for rel in CONFIG:
        p = root / rel
        if p.parent.resolve(strict=True) != p.parent:
            raise ValueError('unexpected configuration path')
        with_fd = os.open(p.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            digest(with_fd, p.name, rel)
        finally:
            os.close(with_fd)
    save = root / SAVE
    if save.resolve(strict=True) != save or not save.is_dir():
        raise ValueError('save directory')
    def failed(error):
        raise error
    for path, dirs, names, parent in os.fwalk(save, onerror=failed):
        if any(os.path.islink(Path(path)/d) for d in dirs):
            raise ValueError('unexpected save link')
        for leaf in names:
            digest(parent, leaf, str((Path(path)/leaf).relative_to(root)))
    if count <= len(CONFIG):
        raise ValueError('empty save')
    return files


def ready():
    try:
        root = Path(member_site.root())
        meta = RECOVERY.stat()
        if (meta.st_uid != 0 or meta.st_mode & 0o077 or RECOVERY.resolve(strict=True) != RECOVERY
                or (RECOVERY/'instance').read_text().strip() != str(root)):
            return False
        return fingerprint(root) == fingerprint(RECOVERY)
    except (OSError, ValueError, RuntimeError):
        return False
