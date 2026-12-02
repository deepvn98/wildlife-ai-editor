"""Library paths that do not depend on WHERE in the person's folder tree the SFX live.

The person picks one folder (for example "Kho sound") and every sub-folder is used. The files' relative paths therefore change with the chosen folder ("Ambient/wind grass.mp3" when
"Sound" is picked, "Sound/Ambient/wind grass.mp3" when its parent is picked). Everything that names a file or a folder (the person's override files, the stand-in sounds, the preferred files,
the animal-call folders) is matched on the TAIL of the path, case-insensitively, so it keeps working whichever folder level was chosen. Music folders are skipped (the Sound Designer places no music).
"""
from typing import Any, Iterable, Optional


def segs(rel: str) -> list[str]:
    return [s for s in str(rel).replace("\\", "/").split("/") if s]


def tails(rel: str) -> list[str]:
    """'a/b/c.wav' -> ['a/b/c.wav', 'b/c.wav', 'c.wav']"""
    s = segs(rel)
    return ["/".join(s[i:]) for i in range(len(s))]


def lookup(d: Optional[dict], rel: str) -> Any:
    """The value stored under rel, or under any tail of it (exact case first, then case-insensitive). None when nothing matches."""
    if not d:
        return None
    ts = tails(rel)
    for t in ts:
        if t in d:
            return d[t]
    low = {str(k).lower(): v for k, v in d.items()}
    for t in ts:
        if t.lower() in low:
            return low[t.lower()]
    return None


def matches(rel: str, key: str) -> bool:
    """rel is the file named by key, whichever folder level the library was picked at."""
    r, k = "/".join(segs(rel)).lower(), "/".join(segs(key)).lower()
    return r == k or r.endswith("/" + k)


def any_match(rel: str, keys: Iterable[str]) -> bool:
    return any(matches(rel, k) for k in keys)


def tail_startswith(rel: str, prefix: str) -> bool:
    """Some tail of rel starts with prefix: 'Sound/Buffalo/buffalo cow9.wav' starts with 'buffalo/buffalo cow'."""
    p = prefix.lower()
    return any(t.lower().startswith(p) for t in tails(rel))


def dirs(rel: str) -> list[str]:
    return [s.lower() for s in segs(rel)[:-1]]


def in_any_folder(rel: str, names: Iterable[str]) -> bool:
    n = {x.lower() for x in names}
    return any(d in n for d in dirs(rel))


def is_music(rel: str) -> bool:
    """A folder named like music on the way to the file (Nhạc epic, Music ...): the Sound Designer places no music, so such folders are not even scanned."""
    return any(d.startswith("nhạc") or d.startswith("music") for d in dirs(rel))
