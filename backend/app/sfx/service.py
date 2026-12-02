"""Auto SFX service: analyse the locked timeline locally, plan SFX + Ambience, write them to Premiere through the existing bridge, take them out again.

Order of every write (fail closed): Picture Lock must verify VALID against a fresh readback -> the plan must belong to exactly that lock -> the library files must exist ->
only clips named "ANM_SFX|<ROLE>|<cue>" on tracks that hold nothing else are written -> everything is read back -> the picture is verified again. Nothing is saved from here (the person presses Ctrl+S).
Nothing leaves this machine: the analysis is a local worker process and the library is a local folder.
"""
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.core.errors import AppError
from app.picturelock.verify import VALID
from app.sfx import analysis as an
from app.sfx.ambience import AmbienceIndex
from app.sfx.config import resolve, sfx_data_dir
from app.sfx.library import SfxLibrary
from app.sfx import mix, narration
from app.sfx.planner import LAYER_ROLE, ROLES, PlannerConfig, plan_sfx
from app.sfx.store import SfxStore
from app.sfx.timeline import footage_clips

PREFIX = "ANM_SFX|"
SCHEMA = 1
BATCH = 6
TPS = 254016000000


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SfxService:
    def __init__(self, projects: Any, bridge: Any, picture_lock: Any, jobs: Any, settings_loader: Optional[Callable[[], dict]] = None, planner_config: Optional[PlannerConfig] = None):
        self.projects, self.bridge, self.lock, self.jobs = projects, bridge, picture_lock, jobs
        self._settings = settings_loader
        self.planner_config = planner_config
        self.worker_override: Optional[Path] = None         # tests run a stand-in worker
        self._audio: dict[str, Any] = {}                    # the live audio inventory of the last analysis readback (where the Voice is now)

    # ------------------------------------------------------------------ helpers
    def store(self, pid: str) -> SfxStore:
        return SfxStore(self.projects.project_dir(pid))

    def paths(self):
        return resolve(None, self._settings)

    def _locked(self, pid: str) -> dict:
        store = self.lock.store(pid)
        try:
            doc = store.load() if store.current() else None
        except Exception as e:  # noqa: BLE001
            raise AppError("picture_lock_unusable", f"The Picture Lock cannot be read: {e}", 409) from None
        if doc is None:
            raise AppError("not_locked", "Lock the picture first (Picture Lock), then run the automatic SFX.", 409)
        return doc

    async def _require_valid(self, pid: str, with_audio: bool = False) -> dict:
        """A fresh readback of Premiere, compared with the lock. Anything but VALID stops the operation. With `with_audio` the live audio inventory of that readback is kept in `self._audio[pid]`."""
        res = await self.lock.verify_current(pid, with_audio=with_audio)
        if with_audio:
            self._audio[pid] = res.get("audio_inventory")
        if res.get("result") != VALID:
            why = "; ".join(r.get("message", "") for r in (res.get("reasons") or [])[:3]) or "the picture could not be verified"
            raise AppError("picture_not_verified", f"The picture is not verified against the Picture Lock ({res.get('result')}): {why}", 409, {"verify": {k: v for k, v in res.items() if k != "blockers"}})
        return self._locked(pid)

    # ------------------------------------------------------------------ status (no Premiere access)
    def status(self, pid: str) -> dict:
        paths = self.paths()
        store = self.store(pid)
        out: dict[str, Any] = {"ready": not paths.problems, "problems": paths.problems, "settings": {"library_path": str(paths.library) if paths.library else None,
                               "analysis_python": str(paths.analysis_python) if paths.analysis_python else None, "yolo_weights": str(paths.yolo_weights) if paths.yolo_weights else None},
                               "roles": ROLES, "prefix": PREFIX}
        try:
            lock = self.lock.store(pid).load() if self.lock.store(pid).current() else None
        except Exception:  # noqa: BLE001
            lock = None
        out["locked"] = bool(lock)
        if lock:
            clips = footage_clips(lock)
            cached = sum(1 for c in clips if an.load_cached(store.analysis_dir, c.key))
            out["lock"] = {"version": lock["lock_version"], "fingerprint": lock["fingerprint"]["value"], "footage_clips": len(clips), "analysed_clips": cached,
                           "estimated_analysis_minutes": round(sum(min(c.out_s - c.in_s, 12.0) * 4.0 for c in clips if not an.load_cached(store.analysis_dir, c.key)) / 60.0, 1)}
        plan = store.load_plan()
        if plan:
            out["plan"] = {"version": plan["plan_version"], "created_at": plan["created_at"], "lock_version": plan["lock_version"], "current": bool(lock and plan["lock_fingerprint"] == lock["fingerprint"]["value"]),
                           "stats": plan["stats"], "notes": plan.get("notes", []), "gaps": plan.get("gaps", [])[:20], "skipped_count": len(plan.get("skipped", [])), "skipped_sample": plan.get("skipped", [])[:12],
                           "limits": plan.get("limits", [])}
        ap = store.load_applied()
        if ap:
            out["applied"] = ap
        out["narration"] = self.narration_status(pid)
        job = self.jobs.active_job(f"sfx_analyse:{pid}") or self.jobs.active_job(f"sfx_tags:{pid}")
        if job:
            out["job"] = job.info().model_dump()
        return out

    # ------------------------------------------------------------------ analyse + plan (background job)
    async def start_analysis(self, pid: str) -> Any:
        paths = self.paths()
        if paths.problems:
            raise AppError(paths.problems[0]["code"], paths.problems[0]["message"], 409, {"problems": paths.problems})
        lock = await self._require_valid(pid, with_audio=True)
        audio = self._audio.pop(pid, None)

        def run(ctx):
            return self._analyse_and_plan(pid, lock, ctx, audio)
        return self.jobs.start("sfx_analyse", pid, run, key=f"sfx_analyse:{pid}")

    def _analyse_and_plan(self, pid: str, lock: dict, ctx, audio: Optional[dict] = None) -> dict:
        paths = self.paths()
        store = self.store(pid)
        clips = footage_clips(lock)
        if not clips:
            raise AppError("no_footage", "The locked timeline has no footage clips to analyse.", 409)
        todo, seen = [], set()
        for c in clips:
            if c.key in seen or an.load_cached(store.analysis_dir, c.key):
                continue
            seen.add(c.key)
            todo.append({"key": c.key, "path": c.media, "in_s": c.in_s, "out_s": c.out_s})
        failed: dict = {}
        if todo:
            total = len(todo)
            ctx.progress(0.02, f"Analysing {total} clip(s) on this machine", "sfx_analysing", {"n": total})
            state = {"n": 0}

            def on_event(ev: dict) -> None:
                ctx.check_cancel()
                if ev.get("event") in ("clip_done", "clip_failed"):
                    state["n"] += 1
                    ctx.progress(0.02 + 0.88 * state["n"] / total, f"Analysed {state['n']} of {total} clip(s)", "sfx_analysing_n", {"n": state["n"], "of": total})
                elif ev.get("event") == "models_ready":
                    ctx.progress(0.04, "Models loaded", "sfx_models_ready")
            r = an.run_worker(paths.analysis_python, paths.yolo_weights, todo, store.analysis_dir, store.work_dir, on_event, ctx._job.cancel_requested, worker=self.worker_override)
            failed = r["failed"]
            if r["fatal"]:
                raise AppError("analysis_failed", f"The local analysis could not run: {r['fatal']}", 500)
        ctx.progress(0.92, "Reading the SFX library", "sfx_library")
        sfx_data_dir().mkdir(parents=True, exist_ok=True)
        lib = SfxLibrary.scan(paths.library, cache_path=paths.library_cache, overrides_path=paths.footstep_overrides)
        amb = AmbienceIndex.build(lib, paths.ambience_overrides, stats_cache=paths.stats_cache)
        ctx.progress(0.97, "Planning", "sfx_planning")
        analyses = {c.key: an.load_cached(store.analysis_dir, c.key) for c in clips}
        narr = self._narration(pid, audio)
        voice = self._voice_loudness(pid)
        plan = plan_sfx(clips, analyses, lib, amb, self.planner_config, seed=lock["fingerprint"]["value"][:12], narration=narr, voice=voice)
        doc = {"schema_version": SCHEMA, "created_at": stamp(), "project_id": pid, "lock_version": lock["lock_version"], "lock_fingerprint": lock["fingerprint"]["value"],
               "project_path": lock["project"]["path"], "sequence_id": lock["sequence"]["id"], "library_root": str(paths.library).replace("\\", "/"),
               "tracks": plan["tracks"], "skipped": plan["skipped"], "gaps": plan["gaps"], "stats": {**plan["stats"], "analysis_failed": len(failed)}, "notes": plan["notes"], "scenes": plan["scenes"], "narration": plan.get("narration"), "mix": plan.get("mix"),
               "analysis_failures": failed, "ambience_warnings": amb.warnings,
               "limits": ["Chosen from the analysis of the picture and the file names of the library: nothing was listened to, and the quality target is about 80-90 percent, not exact.",
                          "Files the person approved by name are used but are not recorded as heard.",
                          "Day / night and the habitat are not detected from the picture yet (documentary default: day, grassland).",
                          "Mother-lion tenderness, cub detection and open-mouth growls are estimates and can be a few seconds off."]}
        version = store.save_plan(doc)
        store.log({"at": stamp(), "operation": "analyse_plan", "plan_version": version, "stats": doc["stats"]})
        return {"plan_version": version, "stats": doc["stats"], "analysis_failed": len(failed)}

    def _paths_of(self, pid: str):
        from app.build.store import Paths

        return Paths(self.projects.project_dir(pid))

    def _voice_loudness(self, pid: str):
        """How loud the narration is after its Level (measured from the pipeline's voice files): the mix guard keeps the stacked animal layers under it. None when it cannot be measured."""
        try:
            return mix.measure_voice(self._paths_of(pid), narration.part_ids(self._paths_of(pid)), self.paths().voice_gain_db)
        except Exception:  # noqa: BLE001
            return None

    def _narration(self, pid: str, audio: Optional[dict]):
        """The narration context for the plan, read locally (no Claude): the labels of Step 3 mapped onto the live position of the Voice. Anything missing or unverifiable means Vision-only for that part."""
        try:
            return narration.build(self._paths_of(pid), audio)
        except Exception:  # noqa: BLE001 - the plan never fails because of the narration; it falls back to the picture alone
            return None

    def narration_status(self, pid: str) -> dict:
        """Labels present / missing / stale for every part (filesystem only) and what the last plan used."""
        out = narration.tag_status(self._paths_of(pid))
        n = (self.store(pid).load_plan() or {}).get("narration")
        if n:
            out["last_plan"] = {"used": n.get("used"), "covered_seconds": n.get("covered_seconds"), "parts": n.get("parts"),
                                "effects": {"kept": (n.get("effects") or {}).get("kept"), "added": len((n.get("effects") or {}).get("added") or []), "removed": len((n.get("effects") or {}).get("removed") or [])},
                                "candidates": len(n.get("candidates") or []), "dropped": len(n.get("dropped") or [])}
        return out

    async def start_tagging(self, pid: str, build_services: Any, force: bool = False) -> Any:
        """Labels the narration of the saved beats with Claude (one call per part that needs it) in a background job. The Step 3 beats, the pipeline state and the Picture Lock are not touched."""
        from app.build.stages import story

        if not narration.part_ids(self._paths_of(pid)):
            raise AppError("no_beats", "Step 3 (the story map) has not run for this project yet: there are no beats to label.", 409)

        def run(ctx):
            return story.tag_sfx_beats(build_services, pid, ctx, force=force)
        return self.jobs.start("sfx_tags", pid, run, key=f"sfx_tags:{pid}")

    # ------------------------------------------------------------------ write to Premiere
    async def apply(self, pid: str) -> dict:
        store = self.store(pid)
        lock = await self._require_valid(pid)
        plan = store.load_plan()
        if plan is None:
            raise AppError("no_plan", "There is no SFX plan yet: run the analysis first.", 409)
        if plan["lock_fingerprint"] != lock["fingerprint"]["value"]:
            raise AppError("plan_outdated", "The plan belongs to an earlier picture. Run the analysis again.", 409)
        root = Path(plan["library_root"])
        missing = sorted({c["sfx"] for cues in plan["tracks"].values() for c in cues if not (root / c["sfx"]).exists()})
        if missing:
            raise AppError("sfx_files_missing", f"{len(missing)} sound file(s) of the plan are no longer in the library, e.g. {missing[0]}. Run the analysis again.", 409, {"missing": missing[:20]})
        target = {"project_path": lock["project"]["path"], "sequence_id": lock["sequence"]["id"], "prefix": PREFIX}
        roles = [r for r in ROLES if plan["tracks"].get(r)]
        if not roles:
            raise AppError("empty_plan", "The plan has no cues to place.", 409)
        placed: dict[str, dict] = {}
        try:
            before = await self.bridge.request("sfxReadTracks", target, timeout=60.0)             # also proves that the panel knows the commands
            # tracks first: the tracks that still hold an earlier run's clips are recognised by those clips and reused; only then are the old clips (the app's own) taken out
            ens = await self.bridge.request("sfxEnsureTracks", {**target, "roles": roles}, timeout=120.0)
            await self.bridge.request("sfxRemove", target, timeout=120.0)
            for role in roles:
                cues = plan["tracks"][role]
                results = []
                for i in range(0, len(cues), BATCH):
                    batch = [{"cue_id": c["cue_id"], "sfx": str(root / c["sfx"]).replace("\\", "/"), "start": c["start"], "duration": c["duration"], "src_offset": c["src_offset"], "gain_db": c["gain_db"]} for c in cues[i:i + BATCH]]
                    r = await self.bridge.request("sfxPlace", {**target, "track_index": ens["map"][role], "role": role, "cues": batch}, timeout=180.0)
                    results += r["results"]
                ok = [x for x in results if x.get("placed")]
                placed[role] = {"track_index": ens["map"][role], "planned": len(cues), "placed": len(ok), "failed": [{"cue_id": x["cue_id"], "reason": x.get("reason"), "err": x.get("err")} for x in results if not x.get("placed")],
                                "levels_not_set": [x["cue_id"] for x in ok if not (x.get("gain") or {}).get("set")]}
            after = await self.bridge.request("sfxReadTracks", target, timeout=60.0)
        except AppError as e:
            if "Lệnh không tồn tại" in e.message or "Unknown command" in e.message:
                store.log({"at": stamp(), "operation": "apply", "ok": False, "error": {"code": "panel_outdated", "message": e.message}})
                raise AppError("panel_outdated", "The ANM Video Assistant panel in Premiere is an older version without the SFX commands. Run anm-premiere-panel/install.ps1, then restart Premiere (or close and reopen the panel). Nothing was written.", 409) from None
            await self._rollback(target)
            store.log({"at": stamp(), "operation": "apply", "ok": False, "error": {"code": e.code, "message": e.message}})
            raise AppError(e.code, f"Writing to Premiere stopped and the automatic SFX written so far were removed: {e.message}", e.status_code) from None
        ours = sum(t["ours"] for t in after["tracks"])
        expected = sum(v["placed"] for v in placed.values())
        voice = await self._set_voice(lock, target, self.paths().voice_gain_db)
        verify = await self.lock.verify_current(pid)
        ok = ours == expected and verify.get("result") == VALID
        manifest = {"applied_at": stamp(), "plan_version": plan["plan_version"], "lock_version": lock["lock_version"], "tracks": placed, "created_tracks": ens["created"], "audio_tracks_before": before["audio_track_count"],
                    "audio_tracks_after": after["audio_track_count"], "clips_in_premiere": ours, "clips_expected": expected, "picture_still_valid": verify.get("result") == VALID, "voice": voice,
                    "saved": False, "note": "Not saved: press Ctrl+S in Premiere to keep it."}
        store.save_applied(manifest)
        store.log({"at": stamp(), "operation": "apply", "ok": ok, "clips": ours, "expected": expected})
        if not ok:
            raise AppError("apply_not_verified", f"Premiere holds {ours} automatic clips but {expected} were expected, or the picture changed: use Remove to take them out.", 409, {"manifest": manifest})
        return {"ok": True, "applied": manifest}

    @staticmethod
    def _voice_files(lock: dict) -> list[str]:
        """The narration FILES of the verified lock (the app's own voice files). The clips are found live in Premiere: the audio of a lock can be out of date (the person may move the voice after it)."""
        seen: dict[str, None] = {}
        for tr in lock.get("audio_inventory", {}).get("tracks", []):
            for c in tr.get("clips", []):
                if c.get("app_voice") and c.get("media"):
                    seen[c["media"]] = None
        return list(seen)

    async def _set_voice(self, lock: dict, target: dict, gain_db: Optional[float]) -> dict:
        """Narration to +10 dB (default). Never fatal: a problem is reported in the manifest, the SFX stay."""
        if gain_db is None:
            return {"enabled": False}
        files = self._voice_files(lock)
        if not files:
            return {"enabled": True, "gain_db": gain_db, "clips": 0, "note": "no narration file of the app was found in the Picture Lock"}
        try:
            r = await self.bridge.request("sfxSetClipLevels", {**target, "items": [{"media": m, "gain_db": gain_db} for m in files]}, timeout=120.0)
        except AppError as e:
            return {"enabled": True, "gain_db": gain_db, "clips": 0, "error": e.message[:200], "note": "the narration level was NOT changed (reinstall the panel if it is an older version)"}
        before, failed, done = [], [], 0
        for x in r["results"]:
            if not x.get("found"):
                failed.append({"media": x["media"], "reason": "not found in the open sequence"})
            for c in x.get("clips", []):
                if c.get("set"):
                    done += 1
                    before.append({"media": x["media"], "start": c["start"], "before_db": c.get("before_db")})
                else:
                    failed.append({"media": x["media"], "start": c.get("start"), "reason": c.get("reason") or "not set"})
        return {"enabled": True, "gain_db": gain_db, "clips": done, "before": before, "failed": failed}

    async def _restore_voice(self, applied: Optional[dict], target: dict) -> Optional[dict]:
        v = (applied or {}).get("voice") or {}
        if not v.get("before"):
            return None
        try:
            r = await self.bridge.request("sfxSetClipLevels", {**target, "items": [{"media": b["media"], "start": b["start"], "gain_db": b["before_db"] if b["before_db"] is not None else 0.0} for b in v["before"]]}, timeout=120.0)
        except AppError as e:
            return {"restored": 0, "error": e.message[:200]}
        return {"restored": sum(1 for x in r["results"] if x.get("set")), "of": len(v["before"])}

    async def _rollback(self, target: dict) -> None:
        try:
            await self.bridge.request("sfxRemove", target, timeout=120.0)
        except AppError:
            pass

    async def remove(self, pid: str) -> dict:
        lock = self._locked(pid)
        target = {"project_path": lock["project"]["path"], "sequence_id": lock["sequence"]["id"], "prefix": PREFIX}
        store = self.store(pid)
        r = await self.bridge.request("sfxRemove", target, timeout=120.0)
        voice = await self._restore_voice(store.load_applied(), target)               # the narration goes back to the level it had before the SFX were written
        store.clear_applied()
        store.log({"at": stamp(), "operation": "remove", "removed": r["removed"], "voice": voice})
        return {"ok": True, "removed": r["removed"], "voice": voice, "note": "The empty audio tracks stay: delete them in Premiere if you do not want them."}
