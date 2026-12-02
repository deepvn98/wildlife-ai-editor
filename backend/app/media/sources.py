"""Footage sources of a part: Own / Stock labels with inheritance, and the identity of a footage file.

* A source is a folder the user added and labelled. Everything under it inherits the label unless a sub-folder (or file) carries its own override.
  The label is never guessed from the pictures; the default is `own`.
* A file is identified by its full normalised path (`file_key`), never by its name or its path relative to some folder, so two files with the same name in
  different folders are two different files.
Nothing here touches the files: it only reads folder listings.
"""
import difflib
import hashlib
import os
import re
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

from app.core.errors import AppError
from app.schemas.models import FootageSource, KindOverride, Segment

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".mxf", ".m4v", ".webm", ".mts", ".m2ts", ".wmv"}  # the same list as the build preflight


# ------------------------------------------------------------------ identity
def norm(path: str) -> str:
    """Case-insensitive, separator-insensitive, absolute form of a path (Windows semantics)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def file_key(path: str) -> str:
    """The identity of a footage file: its full normalised path with links resolved."""
    return os.path.normcase(os.path.realpath(str(path)))


def clip_identity(path: str) -> dict:
    """file_key plus size and modification time: a new key when the file on disk really changed."""
    st = os.stat(path)
    return {"file_key": file_key(path), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def clip_id_v2(path: str) -> str:
    """A short stable id built from the full path (not from a path relative to a folder), so it cannot collide across folders. Used by milestone 2 projects;
    older projects keep the ids their saved analyses already use."""
    i = clip_identity(path)
    return hashlib.sha1(f"{i['file_key']}|{i['size']}|{i['mtime_ns']}".encode()).hexdigest()[:12]


def is_inside(child: str, parent: str) -> bool:
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


# ------------------------------------------------------------------ labels
def effective_kind(path: str, source: FootageSource) -> str:
    """The label of a file or folder: the longest override that contains it, otherwise the source's own label."""
    best: Optional[KindOverride] = None
    for o in source.overrides:
        if is_inside(path, o.path) and (best is None or len(norm(o.path)) > len(norm(best.path))):
            best = o
    return best.kind if best else source.kind


def check_new_source(segment: Segment, path: str) -> None:
    """A folder already in the part, or one that contains / sits inside another source, would count files twice. Sub-folders are labelled with overrides."""
    for s in segment.sources:
        if norm(s.path) == norm(path):
            raise AppError("already_added", "This folder is already a footage source of the part.", 409)
        if is_inside(path, s.path):
            raise AppError("source_overlap", "This folder is inside a source that is already added. To label it differently, change the label of that sub-folder in the source.", 409,
                           {"inside": s.path})
        if is_inside(s.path, path):
            raise AppError("source_overlap", "This folder contains a source that is already added. Remove that source first, or add only the parts you need.", 409, {"contains": s.path})


def check_override(source: FootageSource, path: str) -> None:
    if not is_inside(path, source.path) or norm(path) == norm(source.path):
        raise AppError("override_outside_source", "The override must be a folder or file inside the source (use the source's own label for the source itself).", 422)


# ------------------------------------------------------------------ listing
def list_files(source: FootageSource) -> list[dict]:
    """Every video under the source with its identity and effective label, sorted by path. Unreadable sub-folders are skipped."""
    out: list[dict] = []
    root = Path(source.path)
    if not root.is_dir():
        return out
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS:
                p = str(Path(dirpath) / f)
                out.append({"path": p, "name": f, "file_key": file_key(p), "source_id": source.source_id, "kind": effective_kind(p, source)})
    return sorted(out, key=lambda x: x["path"].lower())


def library(segment: Segment) -> dict:
    """What the part's footage looks like with the labels applied: counts per label, the immediate sub-folders of every source (with whether the label is
    inherited), the files that are one file reached by two routes, and the file names that occur in more than one folder."""
    sources, seen, dup_keys, names = [], {}, [], {}
    totals = {"own": 0, "stock": 0}
    for s in segment.sources:
        files = list_files(s)
        counts = {"own": 0, "stock": 0}
        for f in files:
            counts[f["kind"]] += 1
            totals[f["kind"]] += 1
            if f["file_key"] in seen:
                dup_keys.append(f["file_key"])
            seen[f["file_key"]] = f["path"]
            names.setdefault(f["name"].lower(), []).append(f["path"])
        subs = []
        if Path(s.path).is_dir():
            try:
                for e in sorted(os.scandir(s.path), key=lambda e: e.name.lower()):
                    if e.is_dir(follow_symlinks=False):
                        k = effective_kind(e.path, s)
                        has_override = any(norm(o.path) == norm(e.path) for o in s.overrides)
                        n = sum(1 for f in files if is_inside(f["path"], e.path))
                        subs.append({"path": e.path, "name": e.name, "kind": k, "inherited": not has_override, "video_files": n})
            except OSError:
                pass
        sources.append({"source_id": s.source_id, "path": s.path, "kind": s.kind, "exists": Path(s.path).is_dir(), "video_files": len(files), "own": counts["own"], "stock": counts["stock"],
                        "subfolders": subs})
    return {"sources": sources, "own_files": totals["own"], "stock_files": totals["stock"], "duplicate_files": sorted(set(dup_keys)),
            "name_collisions": sorted(n for n, ps in names.items() if len(ps) > 1)}


# ------------------------------------------------------------------ the order of the Own clips
def natural_key(text: str) -> tuple:
    """1, 2, 10 (not 1, 10, 2): digits compare as numbers, everything else as lower-case text."""
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", text.lower()) if t != "")


def own_order(segment: Segment) -> dict:
    """The Own clips of a part in the order the user prepared them, decided only by the input and stable between runs: the sources in the order they were
    added, and inside a source the natural order of the path relative to the source folder. The file system's listing order is never used.
    `clear` is true when every Own file name carries a number and no two share the same numbers; otherwise the user is asked to confirm the order shown."""
    files: list[dict] = []
    for s in segment.sources:
        rows = [f for f in list_files(s) if f["kind"] == "own"]
        rows.sort(key=lambda f: natural_key(os.path.relpath(f["path"], s.path).replace("\\", "/")))
        files += rows
    numbers = []
    for f in files:
        nums = tuple(int(x) for x in re.findall(r"\d+", os.path.splitext(f["name"])[0]))
        numbers.append(nums)
    clear = bool(files) and all(numbers) and len(set(numbers)) == len(numbers)
    fp = hashlib.sha1("|".join(f["file_key"] for f in files).encode()).hexdigest()[:12]
    out = [{"order": i + 1, "name": f["name"], "path": f["path"], "file_key": f["file_key"], "source_id": f["source_id"]} for i, f in enumerate(files)]
    return {"files": out, "clear": clear, "fingerprint": fp, "confirmed": clear or segment.own_order_confirmed_for == fp}


def has_texts(c) -> bool:
    return bool(c.from_text.strip() and c.to_text.strip())


def norm_text(text: str) -> str:
    """Case, punctuation and spacing do not make two sentences different: the words and their order do."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def resolve_texts(from_text: str, to_text: str, sentences: list[dict], part_name: str = "") -> tuple[int, int]:
    """The sentence numbers (1-based, inclusive) of the first and the last climax sentence the user copied from the script. An exact match of the words (a sentence
    that contains the copied text also counts); never a guess: no match, several matches or an end before the start is an error the user can fix."""
    where = f" in part {part_name}" if part_name else ""
    details = {"parts": [part_name] if part_name else []}

    def hits(text: str, lo: int, last: bool = False) -> list[int]:
        key = norm_text(text)
        if not key:
            return []
        pool = [s for s in sentences if s["n"] >= lo]
        norms = [norm_text(s["text"]) for s in pool]
        exact = [s["n"] for s, t in zip(pool, norms) if t == key]
        if exact:
            return exact
        contained = [s["n"] for s, t in zip(pool, norms) if key in t]
        if contained:
            return contained
        # The transcriber may split one script sentence at a pause (or mishear a word): try windows of 2-3 consecutive sentences, then a close fuzzy match.
        out: list[int] = []
        for i in range(len(pool)):
            for w in (2, 3):
                if i + w > len(pool):
                    break
                joined = " ".join(norms[i:i + w])
                if key in joined:
                    out.append(pool[i + w - 1]["n"] if last else pool[i]["n"])
                    break
        if out:
            return out
        scored = []
        for s, t in zip(pool, norms):
            r = difflib.SequenceMatcher(None, key, t).ratio()
            if r >= 0.8:
                scored.append((r, s["n"]))
        if scored:
            best = max(r for r, _ in scored)
            return [n for r, n in scored if r >= best - 0.02]
        return []

    a_hits = hits(from_text, 1)
    if not a_hits:
        raise AppError("climax_text_not_found", f"The first climax sentence{where} was not found in the transcribed voice. Copy it exactly from the script.", 422, {**details, "which": "from"})
    if len(a_hits) > 1:
        raise AppError("climax_text_ambiguous", f"The first climax sentence{where} appears {len(a_hits)} times in the voice (sentences {a_hits[:6]}). Copy a sentence that appears once.", 422, {**details, "which": "from", "sentences": a_hits[:10]})
    a = a_hits[0]
    b_hits = hits(to_text, a, True)
    if not b_hits:
        if hits(to_text, 1, True):
            raise AppError("climax_text_order", f"The last climax sentence{where} comes before the first one in the voice.", 422, {**details, "which": "to"})
        raise AppError("climax_text_not_found", f"The last climax sentence{where} was not found in the transcribed voice. Copy it exactly from the script.", 422, {**details, "which": "to"})
    if len(b_hits) > 1:
        raise AppError("climax_text_ambiguous", f"The last climax sentence{where} appears {len(b_hits)} times after the first one (sentences {b_hits[:6]}). Copy a sentence that appears once.", 422, {**details, "which": "to", "sentences": b_hits[:10]})
    return a, b_hits[0]


def climax_ready(segment: Segment) -> bool:
    """The picture plan may use the climax range: it is the user's own (the two copied sentences are matched against the transcript when the steps run), or a proposal the user confirmed."""
    c = segment.climax
    if has_texts(c):
        return True
    if c.from_sentence is None or c.to_sentence is None:
        return False
    return c.range_source == "user" or c.range_confirmed


def description_fingerprint(text: str) -> str:
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:12]


def guide_provided(segment: Segment) -> bool:
    c = segment.climax
    return bool(c.description.strip()) or has_texts(c) or (c.from_sentence is not None and c.to_sentence is not None)


def new_source_id(existing: Iterable[FootageSource]) -> str:
    used = {s.source_id for s in existing}
    n = 1
    while f"src_{n}" in used or (n == 1 and "src_main" in used):
        n += 1
    return f"src_{n}"
