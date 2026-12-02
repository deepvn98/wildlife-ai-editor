# Wildlife AI Editor

Desktop app (Electron + React + TypeScript) with a Python FastAPI backend. **No database**: everything is stored as JSON files inside a workspace folder you choose.

## Run

```powershell
npm install
node node_modules/electron/install.js    # only if node_modules/electron/dist is missing
cd backend; python -m venv .venv; .\.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" pydantic send2trash pytest httpx; cd ..
npm run dev        # Vite + Electron with hot reload
npm start          # production build of the UI + Electron
npm run test:backend
```

`scripts/run-electron.cjs` removes `ELECTRON_RUN_AS_NODE`, which VS Code sets and which breaks `require("electron")`.

## Layout

- `backend/app` — API (`api/`), `workspace/`, `projects/`, `storage/file_storage.py` (atomic JSON + `.bak` recovery).
- `electron/` — main process, preload, `backend-manager.js` (random port + per-session token, kills the process tree on exit).
- `frontend/src` — React UI, Zustand store (`stores/appStore.ts`), API client (`services/api.ts`).

## Status

Working: workspace + projects (JSON, Recycle Bin, recovery), parts (footage folder + voice, drag to reorder), shared music/SFX,
Claude link (Claude Code on this machine or an API key in Windows Credential Manager), Premiere bridge (CEP panel over WebSocket),
Save Project (validates inputs, saves; never touches Premiere), background tasks with progress/cancel.

**Build Video / Edit Plan** follows `skills/wildlife-documentary-editor` (v4.0.0, shipped with the app):
- Step 1 preflight: real checks of inputs and tools. **Built.**
- Step 2 transcription: faster-whisper `medium.en` (model cached per machine in `%LOCALAPPDATA%\WildlifeAIEditor\models`, ~1.5 GB,
  downloaded on first use), word timing, ffmpeg-measured silence and safe pause points. Artifacts in
  `projects/<id>/parts/<part_id>/transcription/`. **Built.**
- Steps 3-11 (story map + beats, pacing pass A, footage analysis, pacing pass B, edited-voice WAV, action sequences, picture plan, sequence review,
  validation, auto-approval): **Built and tested with a fake Claude; the earlier version was verified with the real Claude Code (Sonnet 5.5) on real media.**
  Claude is called headless with a JSON schema (`claude -p --json-schema`, tools off; `--tools Read` only for looking at footage contact sheets).
  Python validates every answer (coverage, safe gaps, real clip ranges, each clip file used at most once in the whole film, phases never going back) and asks Claude to correct a rejected one.
  Every call is saved in `projects/<id>/ai/calls/`.
- **Pause rule (user):** two consecutive sentences are 5.5 s apart in the edited voice. Python applies it at every sentence boundary the audio proved silent;
  Claude only groups closely linked supporting sentences and gives them a shorter gap (pass A), pass B may retune those gaps only.
- **Visual expert:** a second bundled skill, `skills/wildlife-visual-sequence-planner`, drives footage analysis (moments over time: phase, screen direction, energy),
  action sequences (cause-and-effect chains, event verification, missing stages), the continuity-aware picture plan, and a whole-cut review that only reports.
  Picture-planning steps (action sequences, picture plan) never run below High effort.
- Step 10 Premiere execution (`buildSequence` in the panel): implemented and tested against a fake Premiere; **not yet verified in a real Premiere**.
- Approval is automatic by the user's choice (recorded as `approved_by: auto_policy` in `plans/approved/approval.json`).

Run rules: every finished stage is saved to files and reused while its inputs are unchanged (`pipeline.json` is only an index). A failing stage
stops the run there, later stages stay pending, and "Run again from this step" continues to the end. Redoing a stage reruns only the stages that
depend on its changed output. A stage left running by a closed app shows as *interrupted*.

Policy for missing footage: the plan leaves the slot empty (no reuse, no filler); the user adds footage in Premiere (empty slots get red markers).
