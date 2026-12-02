/* ANM Premiere probe (Phase 0) - ExtendScript, ES3 only (no JSON, no let/const, no array helpers).
 *
 * Independent of the production panel (anm-premiere-panel). It is evaluated into Premiere's ExtendScript engine by run_probe.py
 * ($.evalFile) and defines ONE global: ANMPROBE. Every command returns a JSON string {ok, data} or {ok:false, error}.
 *
 * Rules this file enforces:
 *  - READ-ONLY commands (ping, capabilities, listSequences, readSequence) never change anything.
 *  - MUTATING commands refuse to run unless the ACTIVE project lives inside the scratch folder passed as args.scratch AND the active
 *    sequence is named ANMPROBE_*. Nothing else is ever written to, moved or removed.
 *  - A field that cannot be read is reported as {"_err": "..."} and counted. It is never replaced by a default.
 */
var ANMPROBE = (function () {
    var VERSION = "0.1.0";
    var TPS = 254016000000;

    // ---------- tiny JSON ----------
    function esc(s) {
        return String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "\\r").replace(/\t/g, "\\t");
    }
    function stringify(v) {
        if (v === null || v === undefined) return "null";
        var t = typeof v;
        if (t === "number") return isFinite(v) ? String(v) : "null";
        if (t === "boolean") return v ? "true" : "false";
        if (t === "string") return '"' + esc(v) + '"';
        if (v instanceof Array) {
            var a = [];
            for (var i = 0; i < v.length; i++) a.push(stringify(v[i]));
            return "[" + a.join(",") + "]";
        }
        var parts = [];
        for (var k in v) if (v.hasOwnProperty(k)) parts.push('"' + esc(k) + '":' + stringify(v[k]));
        return "{" + parts.join(",") + "}";
    }
    function parse(s) { return (s && s.length) ? eval("(" + s + ")") : {}; }

    // ---------- helpers ----------
    function norm(p) { return String(p || "").replace(/\\/g, "/").toLowerCase(); }
    function now() { return new Date().getTime(); }
    function fail(msg) { throw new Error(msg); }
    function tryGet(fn) {
        try { return { ok: true, v: fn() }; } catch (e) { return { ok: false, err: String((e && e.message) || e) }; }
    }
    // Read one field into obj[key]; on failure store {"_err": ...} and count it (never a default value).
    function field(obj, key, fn, stats) {
        var r = tryGet(fn);
        if (r.ok && r.v !== undefined) { obj[key] = r.v; return true; }
        obj[key] = { _err: r.ok ? "undefined" : r.err };
        if (stats) stats[key] = (stats[key] || 0) + 1;
        return false;
    }
    function timeObj(t) {
        if (t === null || t === undefined) return null;
        var o = {};
        var s = tryGet(function () { return Number(t.seconds); });
        o.seconds = s.ok ? s.v : { _err: s.err };
        var k = tryGet(function () { return String(t.ticks); });
        o.ticks = k.ok ? k.v : { _err: k.err };
        return o;
    }
    function mkTime(sec) { var t = new Time(); t.seconds = Number(sec); return t; }
    function ticksOf(t) { return String(t.ticks); }

    function activeSeq() { return (app.project && app.project.activeSequence) ? app.project.activeSequence : null; }
    function requireSeq() { var s = activeSeq(); if (!s) fail("NO_ACTIVE_SEQUENCE"); return s; }
    function projectPath() { return app.project ? String(app.project.path || "") : ""; }

    // ---------- the safety guard of every mutating command ----------
    function guard(args) {
        if (!args || !args.scratch) fail("GUARD: args.scratch is required for a mutating command");
        if (!app.project) fail("GUARD: no project is open");
        var pp = norm(projectPath()), sc = norm(args.scratch);
        if (sc.charAt(sc.length - 1) !== "/") sc += "/";
        if (!pp || pp.indexOf(sc) !== 0) fail("GUARD: the active project (" + projectPath() + ") is not inside the scratch folder (" + args.scratch + ")");
        var seq = activeSeq();
        if (!seq || String(seq.name).indexOf("ANMPROBE_") !== 0) fail("GUARD: the active sequence is not an ANMPROBE_* sequence");
        return seq;
    }

    // Project-level guard (no sequence needed): the active project must be inside the scratch folder.
    function guardProject(args) {
        if (!args || !args.scratch) fail("GUARD: args.scratch is required");
        if (!app.project) fail("GUARD: no project is open");
        var pp = norm(projectPath()), sc = norm(args.scratch);
        if (sc.charAt(sc.length - 1) !== "/") sc += "/";
        if (!pp || pp.indexOf(sc) !== 0) fail("GUARD: the active project (" + projectPath() + ") is not inside the scratch folder (" + args.scratch + ")");
    }

    // Guard for a REAL project that the person named explicitly: the open project must be exactly that file and the active sequence exactly that id. Nothing else is accepted.
    function guardTarget(args) {
        if (!args || !args.target_project || !args.sequence_id) fail("GUARD: target_project and sequence_id are required");
        if (!app.project) fail("GUARD: no project is open");
        if (norm(projectPath()) !== norm(args.target_project)) fail("GUARD: the open project (" + projectPath() + ") is not the target (" + args.target_project + ")");
        var seq = activeSeq();
        if (!seq || String(seq.sequenceID) !== String(args.sequence_id)) fail("GUARD: the active sequence is not the target sequence");
        return seq;
    }
    function guardAny(args) { return (args && args.target_project) ? guardTarget(args) : guard(args); }

    function tracksOf(seq, kind) { return kind === "A" ? seq.audioTracks : seq.videoTracks; }
    function getTrack(seq, kind, index) {
        var coll = tracksOf(seq, kind);
        if (index < 0 || index >= coll.numTracks) fail("NO_SUCH_TRACK " + kind + index);
        return coll[index];
    }

    function collectItems(bin, map) {
        for (var i = 0; i < bin.children.numItems; i++) {
            var c = bin.children[i];
            if (c.type === ProjectItemType.BIN) collectItems(c, map);
            else { try { map[norm(c.getMediaPath())] = c; } catch (e) {} }
        }
        return map;
    }
    function findBin(parent, name) {
        for (var i = 0; i < parent.children.numItems; i++) {
            var c = parent.children[i];
            if (c.type === ProjectItemType.BIN && c.name === name) return c;
        }
        return null;
    }
    function importIfMissing(paths, binName) {
        var items = collectItems(app.project.rootItem, {}), todo = [];
        for (var i = 0; i < paths.length; i++) if (!items[norm(paths[i])]) todo.push(paths[i]);
        if (todo.length) {
            var bin = findBin(app.project.rootItem, binName) || app.project.rootItem.createBin(binName);
            if (!app.project.importFiles(todo, true, bin, false)) fail("IMPORT_FAILED");
            var waited = 0;
            while (waited < 30000) {
                items = collectItems(app.project.rootItem, {});
                var miss = 0;
                for (var j = 0; j < todo.length; j++) if (!items[norm(todo[j])]) miss++;
                if (!miss) break;
                $.sleep(250); waited += 250;
            }
        }
        items = collectItems(app.project.rootItem, {});
        for (var m = 0; m < paths.length; m++) if (!items[norm(paths[m])]) fail("NOT_IN_PROJECT " + paths[m]);
        return items;
    }

    // ---------- READ: one clip ----------
    function readClip(c, stats) {
        var o = {};
        field(o, "node_id", function () { return String(c.nodeId); }, stats);
        field(o, "name", function () { return String(c.name); }, stats);
        field(o, "type", function () { return String(c.type); }, stats);
        field(o, "media_type", function () { return String(c.mediaType); }, stats);
        field(o, "start", function () { return timeObj(c.start); }, stats);
        field(o, "end", function () { return timeObj(c.end); }, stats);
        field(o, "in_point", function () { return timeObj(c.inPoint); }, stats);
        field(o, "out_point", function () { return timeObj(c.outPoint); }, stats);
        field(o, "duration", function () { return timeObj(c.duration); }, stats);
        field(o, "disabled", function () { return !!c.disabled; }, stats);
        field(o, "speed", function () { return Number(c.getSpeed()); }, stats);
        field(o, "reversed", function () { return !!c.isSpeedReversed(); }, stats);
        field(o, "adjustment", function () { return !!c.isAdjustmentLayer(); }, stats);
        field(o, "linked_count", function () { var l = c.getLinkedItems(); return l ? Number(l.numItems) : 0; }, stats);
        var pi = {};
        field(pi, "node_id", function () { return String(c.projectItem.nodeId); }, stats);
        field(pi, "name", function () { return String(c.projectItem.name); }, stats);
        field(pi, "media_path", function () { return String(c.projectItem.getMediaPath()); }, stats);
        field(pi, "type", function () { return String(c.projectItem.type); }, stats);
        o.project_item = pi;
        return o;
    }

    function readTrack(seq, kind, index, stats) {
        var tr = tracksOf(seq, kind)[index], t = { kind: kind, index: index };
        field(t, "id", function () { return Number(tr.id); }, stats);
        field(t, "name", function () { return String(tr.name); }, stats);
        field(t, "muted", function () { return !!tr.isMuted(); }, stats);
        field(t, "locked", function () { return !!tr.isLocked(); }, stats);
        var n = tryGet(function () { return Number(tr.clips.numItems); });
        t.num_items = n.ok ? n.v : { _err: n.err };
        t.clips = [];
        t.read_errors = [];
        if (n.ok) {
            for (var j = 0; j < n.v; j++) {
                var g = tryGet(function () { return tr.clips[j]; });
                if (!g.ok || !g.v) { t.read_errors.push({ index: j, err: g.ok ? "null clip" : g.err }); continue; }
                var rc = readClip(g.v, stats);
                rc.index = j;
                t.clips.push(rc);
            }
        }
        t.clips_read = t.clips.length;
        return t;
    }

    // ---------- commands ----------
    var commands = {};

    commands.ping = function () {
        return {
            probe_version: VERSION, app: "Premiere Pro", version: String(app.version),
            project: app.project ? String(app.project.name) : null, project_path: app.project ? projectPath() : null,
            sequence: activeSeq() ? String(activeSeq().name) : null, sequence_id: activeSeq() ? String(activeSeq().sequenceID) : null,
            ticks_per_second: TPS
        };
    };

    commands.listSequences = function () {
        var out = [];
        if (!app.project) return out;
        for (var i = 0; i < app.project.sequences.numSequences; i++) {
            var s = app.project.sequences[i];
            out.push({ name: String(s.name), id: String(s.sequenceID) });
        }
        return out;
    };

    // Which API members exist (feature detection only; calls nothing that changes state).
    commands.capabilities = function () {
        var out = { track_item: null, sequence: {}, track: {}, project_item: {}, qe: {}, project: {} };
        var seq = activeSeq();
        function has(o, names, dest) {
            for (var i = 0; i < names.length; i++) { var n = names[i]; var r = tryGet(function () { return typeof o[n]; }); dest[n] = r.ok ? r.v : "error: " + r.err; }
        }
        has(app, ["enableQE", "openDocument", "newProject", "project"], out.project);
        if (app.project) has(app.project, ["save", "saveAs", "closeDocument", "importFiles", "createNewSequenceFromClips", "openSequence", "sequences"], out.project);
        if (seq) {
            has(seq, ["sequenceID", "videoTracks", "audioTracks", "overwriteClip", "insertClip", "markers", "end", "zeroPoint", "timebase", "getPlayerPosition", "setPlayerPosition", "addTracks", "createSubsequence", "getSettings"], out.sequence);
            var tr = null, clip = null;
            for (var k = 0; k < seq.videoTracks.numTracks && !clip; k++) { tr = seq.videoTracks[k]; if (tr.clips.numItems > 0) clip = tr.clips[0]; }
            if (tr) has(tr, ["id", "name", "mediaType", "clips", "isMuted", "setMute", "isLocked", "setLocked", "overwriteClip", "insertClip", "transitions"], out.track);
            if (clip) {
                out.track_item = {};
                has(clip, ["nodeId", "name", "start", "end", "inPoint", "outPoint", "duration", "type", "mediaType", "disabled", "projectItem", "components",
                           "getSpeed", "isSpeedReversed", "isAdjustmentLayer", "isSelected", "setSelected", "getLinkedItems", "remove", "move", "getMGTComponent", "setOverrideColorSpace"], out.track_item);
                if (clip.projectItem) has(clip.projectItem, ["nodeId", "name", "getMediaPath", "type", "treePath", "getProjectMetadata", "getXMPMetadata", "setXMPMetadata", "setInPoint", "setOutPoint", "clearInPoint", "clearOutPoint", "isSequence"], out.project_item);
            }
        }
        var q = tryGet(function () { app.enableQE(); return typeof qe; });
        out.qe.available = q.ok ? q.v : "error: " + q.err;
        if (q.ok && q.v === "object") {
            var qs = tryGet(function () { var s = qe.project.getActiveSequence(); return s ? typeof s.getVideoTrackAt : "no active sequence"; });
            out.qe.getVideoTrackAt = qs.ok ? qs.v : "error: " + qs.err;
            var qa = tryGet(function () { var s = qe.project.getActiveSequence(); return s ? typeof s.addTracks : "no active sequence"; });
            out.qe.addTracks = qa.ok ? qa.v : "error: " + qa.err;
        }
        return out;
    };

    // Read the ACTIVE sequence. args.track = "V"|"A" and args.index select ONE track (paging); otherwise every track.
    commands.readSequence = function (args) {
        var seq = requireSeq(), t0 = now(), stats = {}, out = { probe_version: VERSION };
        field(out, "sequence_id", function () { return String(seq.sequenceID); }, stats);
        field(out, "name", function () { return String(seq.name); }, stats);
        out.project_path = projectPath();
        field(out, "timebase_ticks", function () { return String(seq.timebase); }, stats);
        field(out, "width", function () { return Number(seq.frameSizeHorizontal); }, stats);
        field(out, "height", function () { return Number(seq.frameSizeVertical); }, stats);
        field(out, "end", function () { return String(seq.end); }, stats);
        out.video_track_count = seq.videoTracks.numTracks;
        out.audio_track_count = seq.audioTracks.numTracks;
        out.tracks = [];
        function addAll(kind) {
            var coll = tracksOf(seq, kind);
            for (var i = 0; i < coll.numTracks; i++) out.tracks.push(readTrack(seq, kind, i, stats));
        }
        if (args && args.track) {
            var kind = args.track === "A" ? "A" : "V", idx = Number(args.index || 0);
            if (idx >= tracksOf(seq, kind).numTracks) fail("NO_SUCH_TRACK " + kind + idx);
            out.tracks.push(readTrack(seq, kind, idx, stats));
        } else { addAll("V"); addAll("A"); }
        var expected = 0, read = 0;
        for (var j = 0; j < out.tracks.length; j++) {
            var n = out.tracks[j].num_items;
            if (typeof n === "number") expected += n;
            read += out.tracks[j].clips_read;
        }
        out.clips_expected = expected;
        out.clips_read = read;
        out.complete = (expected === read);
        out.field_errors = stats;
        out.elapsed_ms = now() - t0;
        return out;
    };

    // READ-ONLY session read: refuses unless the open project is exactly args.allow_project (and, when given, the active sequence is args.expect_sequence_id).
    // It never calls a writing function and never changes the project, the sequence or the selection. The probe's scratch guard is NOT involved and is not weakened.
    commands.readLive = function (a) {
        if (!a || !a.allow_project) fail("READONLY: args.allow_project is required");
        if (!app.project) fail("NO_PROJECT: no project is open");
        if (norm(projectPath()) !== norm(a.allow_project)) fail("WRONG_PROJECT: open=" + projectPath() + " allowed=" + a.allow_project);
        var seq = activeSeq();
        if (!seq) fail("NO_ACTIVE_SEQUENCE: no sequence is open in the allowed project");
        if (a.expect_sequence_id && String(seq.sequenceID) !== String(a.expect_sequence_id)) fail("WRONG_SEQUENCE: open=" + String(seq.sequenceID) + " (" + String(seq.name) + ") expected=" + a.expect_sequence_id);
        return commands.readSequence(a);
    };

    // ---------- MUTATING (scratch only) ----------
    function findClip(seq, a) {
        var tr = getTrack(seq, a.track_kind || "V", Number(a.track_index || 0));
        for (var i = 0; i < tr.clips.numItems; i++) {
            var c = tr.clips[i];
            if (a.node_id && String(c.nodeId) === String(a.node_id)) return c;
            if (!a.node_id && a.media && norm(c.projectItem.getMediaPath()) === norm(a.media) && (a.start === undefined || Math.abs(c.start.seconds - Number(a.start)) < 0.02)) return c;
        }
        return null;
    }
    function setRange(item, a, z) { item.setInPoint(a, 4); item.setOutPoint(z, 4); }
    function placeAt(track, item, sec) {
        var before = track.clips.numItems;
        try { track.overwriteClip(item, sec); } catch (e1) { track.overwriteClip(item, mkTime(sec)); }
        if (track.clips.numItems <= before) return null;
        for (var i = track.clips.numItems - 1; i >= 0; i--) if (Math.abs(track.clips[i].start.seconds - sec) < 0.02) return track.clips[i];
        return null;
    }
    function clearTracks(seq) {
        for (var k = 0; k < 2; k++) {
            var coll = k === 0 ? seq.videoTracks : seq.audioTracks;
            for (var t = 0; t < coll.numTracks; t++) for (var i = coll[t].clips.numItems - 1; i >= 0; i--) coll[t].clips[i].remove(0, 0);
        }
    }

    // Create/open the scratch project and build the main probe sequence. Never touches any other project unless args.allow_switch,
    // in which case it is left exactly as it is (never saved by this file) and its path is returned so it can be reopened.
    commands.setupScratch = function (a) {
        if (!a || !a.scratch || !a.media) fail("args.scratch and args.media are required");
        var cur = app.project, curPath = cur ? projectPath() : "", sc = norm(a.scratch) + "/";
        var scratchProj = a.scratch.replace(/\\/g, "/") + "/ANMPROBE.prproj", out = { original_project: null, original_saved: false };
        if (curPath && norm(curPath).indexOf(sc) !== 0) {
            // The probe NEVER saves, closes or modifies the project that was open. The caller has already checked that it has no unsaved changes
            // (and keeps a hash of its file). Premiere replaces it by the scratch project; it is reopened, untouched, at the end.
            if (!a.allow_switch) fail("OTHER_PROJECT_OPEN: " + curPath + " (pass allow_switch to leave it and switch to the scratch project)");
            out.original_project = curPath; out.original_saved = false;
        } else if (cur && !curPath && cur.rootItem && cur.rootItem.children.numItems > 0) {
            fail("UNTITLED_PROJECT_OPEN: save or close it in Premiere first");
        }
        if (!(curPath && norm(curPath) === norm(scratchProj))) {
            var f = new File(scratchProj);
            if (f.exists) { if (!app.openDocument(scratchProj, 1, 1, 1)) fail("OPEN_SCRATCH_FAILED"); }
            else if (!app.newProject(scratchProj)) fail("NEW_SCRATCH_FAILED");
        }
        out.scratch_project = projectPath();
        var m = a.media, paths = [];
        for (var mk in m) if (m.hasOwnProperty(mk)) paths.push(m[mk]);
        var items = importIfMissing(paths, "ANMPROBE");
        var seqName = a.sequence_name || "ANMPROBE_main", seq = null, i;
        for (i = 0; i < app.project.sequences.numSequences; i++) if (app.project.sequences[i].name === seqName) seq = app.project.sequences[i];
        if (!seq) {
            var bin = findBin(app.project.rootItem, "ANMPROBE");
            app.project.createNewSequenceFromClips(seqName, [items[norm(m.stock_a)]], bin);
            for (i = 0; i < app.project.sequences.numSequences; i++) if (app.project.sequences[i].name === seqName) seq = app.project.sequences[i];
        }
        if (!seq) fail("SEQUENCE_NOT_CREATED");
        app.project.openSequence(seq.sequenceID);
        seq = activeSeq();
        clearTracks(seq);
        var v1 = seq.videoTracks[0], v2 = seq.videoTracks[1], placed = [], plan = a.layout || [];
        for (i = 0; i < plan.length; i++) {
            var L = plan[i], it = items[norm(m[L.media])], tr = L.track === 1 ? v2 : v1;
            setRange(it, L.in, L.out);
            var c = placeAt(tr, it, L.at);
            placed.push({ tag: L.tag, ok: !!c, node_id: c ? String(c.nodeId) : null });
        }
        for (var key in items) if (items.hasOwnProperty(key)) { try { items[key].clearInPoint(4); items[key].clearOutPoint(4); } catch (e) {} }
        var voice = placeAt(seq.audioTracks[0], items[norm(m.voice)], 0), music = placeAt(seq.audioTracks[1], items[norm(m.music)], 0);
        out.placed = placed;
        out.voice_placed = !!voice; out.music_placed = !!music;
        out.sequence = String(seq.name); out.sequence_id = String(seq.sequenceID);
        app.project.save();
        return out;
    };

    commands.setName = function (a) {
        var seq = guard(a), c = findClip(seq, a);
        if (!c) fail("CLIP_NOT_FOUND");
        var before = String(c.name);
        c.name = String(a.name);
        return { before: before, after: String(c.name), node_id: String(c.nodeId), written: String(c.name) === String(a.name) };
    };

    // Move a clip to an absolute start (empty area only: refuses if the destination overlaps another clip of the track).
    commands.moveClip = function (a) {
        var seq = guard(a), c = findClip(seq, a);
        if (!c) fail("CLIP_NOT_FOUND");
        var tr = getTrack(seq, a.track_kind || "V", Number(a.track_index || 0)), dur = c.end.seconds - c.start.seconds, to = Number(a.to_seconds);
        for (var i = 0; i < tr.clips.numItems; i++) {
            var o = tr.clips[i];
            if (String(o.nodeId) === String(c.nodeId)) continue;
            if (o.start.seconds < to + dur - 0.001 && o.end.seconds > to + 0.001) fail("DESTINATION_NOT_EMPTY");
        }
        var id0 = String(c.nodeId), s0 = c.start.seconds, tried = [];
        var variants = [
            ["move(Time)", function () { c.move(mkTime(to)); }],
            ["start/end=Time", function () { var d = c.end.seconds - c.start.seconds; c.start = mkTime(to); c.end = mkTime(to + d); }]
        ];
        for (var v = 0; v < variants.length; v++) {
            var r = tryGet(variants[v][1]);
            var moved = tryGet(function () { return Math.abs(c.start.seconds - to) < 0.05; });
            tried.push({ variant: variants[v][0], threw: r.ok ? null : r.err, moved: moved.ok ? moved.v : null });
            if (moved.ok && moved.v) break;
        }
        var again = findClip(seq, { track_kind: a.track_kind, track_index: a.track_index, media: c.projectItem.getMediaPath(), start: to });
        return { node_id_before: id0, node_id_after: again ? String(again.nodeId) : null, start_before: s0, start_after: again ? again.start.seconds : null, tried: tried };
    };

    // Change the source in/out of a clip in place.
    commands.trimClip = function (a) {
        var seq = guard(a), c = findClip(seq, a);
        if (!c) fail("CLIP_NOT_FOUND");
        var id0 = String(c.nodeId), in0 = c.inPoint.seconds, out0 = c.outPoint.seconds, tried = [];
        var variants = [
            ["inPoint/outPoint=Time", function () { if (a.new_in !== undefined) c.inPoint = mkTime(a.new_in); if (a.new_out !== undefined) c.outPoint = mkTime(a.new_out); }]
        ];
        for (var v = 0; v < variants.length; v++) {
            var r = tryGet(variants[v][1]);
            var ok = tryGet(function () { return (a.new_in === undefined || Math.abs(c.inPoint.seconds - a.new_in) < 0.05) && (a.new_out === undefined || Math.abs(c.outPoint.seconds - a.new_out) < 0.05); });
            tried.push({ variant: variants[v][0], threw: r.ok ? null : r.err, trimmed: ok.ok ? ok.v : null });
        }
        return { node_id_before: id0, node_id_after: String(c.nodeId), in_before: in0, out_before: out0, in_after: c.inPoint.seconds, out_after: c.outPoint.seconds, tried: tried };
    };

    // Razor through QE (undocumented API); reports unsupported instead of guessing.
    commands.razorQE = function (a) {
        var seq = guard(a);
        var q = tryGet(function () { app.enableQE(); return qe.project.getActiveSequence(); });
        if (!q.ok || !q.v) return { supported: false, reason: q.ok ? "no QE sequence" : q.err };
        var tr = tryGet(function () { return a.track_kind === "A" ? q.v.getAudioTrackAt(Number(a.track_index || 0)) : q.v.getVideoTrackAt(Number(a.track_index || 0)); });
        if (!tr.ok || !tr.v) return { supported: false, reason: tr.ok ? "no QE track" : tr.err };
        var track = getTrack(seq, a.track_kind || "V", Number(a.track_index || 0)), n0 = track.clips.numItems;
        var fps = TPS / Number(seq.timebase), frames = Math.round(Number(a.at_seconds) * fps), ff = frames % Math.round(fps), secs = Math.floor(frames / Math.round(fps));
        function pad(x) { return (x < 10 ? "0" : "") + x; }
        var tc = pad(Math.floor(secs / 3600)) + ":" + pad(Math.floor(secs % 3600 / 60)) + ":" + pad(secs % 60) + ":" + pad(ff);
        var r = tryGet(function () { tr.v.razor(tc); });
        return { supported: r.ok, threw: r.ok ? null : r.err, timecode: tc, clips_before: n0, clips_after: track.clips.numItems };
    };

    // Save, close and reopen the active (scratch) project in ONE call; the result is also written to disk because panels can reload.
    commands.saveReopen = function (a) {
        guard(a);
        var path = projectPath(), res = { project: path, steps: [] };
        function step(name, fn) { var r = tryGet(fn); res.steps.push({ step: name, ok: r.ok, err: r.ok ? null : r.err }); return r.ok; }
        if (!step("save", function () { if (app.project.save() === false) fail("save returned false"); })) return res;
        if (!step("close", function () { app.project.closeDocument(); })) return res;
        step("open", function () { if (!app.openDocument(path, 1, 1, 1)) fail("openDocument returned false"); });
        res.after = commands.ping();
        try { var f = new File(a.scratch.replace(/\\/g, "/") + "/_reopen_result.json"); f.open("w"); f.write(stringify(res)); f.close(); } catch (e) {}
        return res;
    };

    // Audio track tests: use a free audio track; optionally try to create one.
    commands.audioTracks = function (a) {
        var seq = guard(a), out = { before: seq.audioTracks.numTracks, creation: [] };
        if (a.try_create) {
            var q = tryGet(function () { app.enableQE(); var s = qe.project.getActiveSequence(); s.addTracks(0, 0, 1, 0, 0); });
            out.creation.push({ method: "qe.addTracks", ok: q.ok, err: q.ok ? null : q.err, tracks_after: seq.audioTracks.numTracks });
        }
        out.after = seq.audioTracks.numTracks;
        return out;
    };

    // Place one SFX cue on a track, only if the destination range is EMPTY. Name it so it can be recognised later.
    commands.placeCue = function (a) {
        var seq = guard(a), tr = getTrack(seq, "A", Number(a.track_index)), items = importIfMissing([a.sfx], "ANMPROBE"), it = items[norm(a.sfx)];
        var dur = Number(a.duration), start = Number(a.start);
        for (var i = 0; i < tr.clips.numItems; i++) {
            var o = tr.clips[i];
            if (o.start.seconds < start + dur - 0.001 && o.end.seconds > start + 0.001) return { placed: false, reason: "DESTINATION_NOT_EMPTY", other: String(o.name) };
        }
        var c = placeAt(tr, it, start);
        if (!c) return { placed: false, reason: "OVERWRITE_NO_CLIP" };
        var nm = tryGet(function () { c.name = "ANMPROBE_CUE|" + a.cue_id; return String(c.name); });
        return { placed: true, node_id: String(c.nodeId), start: c.start.seconds, end: c.end.seconds, name: nm.ok ? nm.v : null, name_err: nm.ok ? null : nm.err };
    };

    // Remove only clips that carry this cue's name AND play the SFX file.
    commands.removeCue = function (a) {
        var seq = guardAny(a), tr = getTrack(seq, "A", Number(a.track_index)), removed = [], prefix = a.label_prefix || "ANMPROBE_CUE|";
        for (var i = tr.clips.numItems - 1; i >= 0; i--) {
            var c = tr.clips[i];
            if (String(c.name) === prefix + a.cue_id && norm(c.projectItem.getMediaPath()) === norm(a.sfx)) { removed.push(String(c.nodeId)); c.remove(0, 0); }
        }
        return { removed: removed, left_on_track: tr.clips.numItems };
    };

    // Absolute Volume > Level in dB as Premiere displays it (0 dB = 0.17783 on Premiere 2025, see setGain). Works on a clip whose level was already changed.
    var LEVEL_REF = 0.17783;
    function levelProp(c) {
        for (var i = 0; i < c.components.numItems; i++) {
            var comp = c.components[i];
            if (String(comp.displayName) !== "Volume") continue;
            for (var j = 0; j < comp.properties.numItems; j++) if (String(comp.properties[j].displayName) === "Level") return comp.properties[j];
        }
        return null;
    }
    // Re-set the level of clips THIS tool placed (name = label_prefix + cue_id, on the given track). Reads each level back. Nothing else is touched.
    // a.items: [{cue_id, gain_db}]  a.read_only: only report the current levels in dB (also works for clips that are not ours, e.g. to look at the voice).
    commands.regainCues = function (a) {
        var seq = guardAny(a), tr = getTrack(seq, "A", Number(a.track_index)), prefix = a.label_prefix || "ANMPROBE_CUE|", out = [];
        function db(v) { return Math.round(20 * Math.log(v / LEVEL_REF) / Math.LN10 * 100) / 100; }
        if (a.read_only) {
            for (var i = 0; i < tr.clips.numItems; i++) {
                var p0 = levelProp(tr.clips[i]);
                out.push({ name: String(tr.clips[i].name), start: tr.clips[i].start.seconds, level_db: p0 ? db(Number(p0.getValue())) : null });
            }
            return { levels: out };
        }
        for (var n = 0; n < a.items.length; n++) {
            var q = a.items[n], res = { cue_id: q.cue_id, found: 0, set: false };
            for (var k = 0; k < tr.clips.numItems; k++) {
                var c = tr.clips[k];
                if (String(c.name) !== prefix + q.cue_id) continue;
                res.found++;
                var pr = levelProp(c);
                if (!pr) { res.reason = "NO_VOLUME_LEVEL_PROPERTY"; continue; }
                res.before_db = db(Number(pr.getValue()));
                var r = tryGet(function () { pr.setValue(LEVEL_REF * Math.pow(10, Number(q.gain_db) / 20), true); });
                res.after_db = db(Number(pr.getValue()));
                res.set = r.ok && Math.abs(res.after_db - Number(q.gain_db)) < 0.1;
                if (!r.ok) res.reason = "ERROR " + String(r.err);
            }
            out.push(res);
        }
        return { results: out };
    };

    // Volume > Level of an audio clip. Whether Premiere reports the level as a linear factor (1 = 0 dB) or in dB is not known from here, so the default value decides:
    // 1 means linear, 0 means dB; anything else is left alone. Every number is reported so the real behaviour can be read off the result.
    function setGain(c, db) {
        var out = { requested_db: db, set: false };
        var r = tryGet(function () {
            for (var i = 0; i < c.components.numItems; i++) {
                var comp = c.components[i];
                if (String(comp.displayName) !== "Volume") continue;
                for (var j = 0; j < comp.properties.numItems; j++) {
                    var pr = comp.properties[j];
                    if (String(pr.displayName) !== "Level") continue;
                    out.before = Number(pr.getValue());
                    // Measured on real Premiere 2025 (25.1): a fresh clip reads 0.17783 = 10^(-15/20), i.e. the linear value 1.0 is +15 dB. So "0 dB" is the value the clip started with.
                    var ref = Math.abs(out.before - 0.17783) < 0.002, linear = Math.abs(out.before - 1) < 0.01, isDb = Math.abs(out.before) < 0.01;
                    if (!ref && !linear && !isDb) { out.reason = "UNKNOWN_LEVEL_SCALE"; return; }
                    out.scale = ref ? "premiere_ref" : (linear ? "linear" : "db");
                    pr.setValue(ref ? out.before * Math.pow(10, db / 20) : (linear ? Math.pow(10, db / 20) : db), true);
                    out.after = Number(pr.getValue());
                    out.set = true;
                    return;
                }
            }
            out.reason = "NO_VOLUME_LEVEL_PROPERTY";
        });
        if (!r.ok) out.reason = "ERROR " + String(r.err);
        return out;
    }

    // Place a PLAN of real cues on ONE free audio track: [{cue_id, sfx, start, duration, src_offset, gain_db}].
    // Per cue: the destination range must be EMPTY; the project item's In/Out is set to the wanted source range BEFORE overwriteClip (how the panel trims footage), the item's
    // In/Out is cleared afterwards, the clip is labelled ANMPROBE_CUE|<id>, its level is set when the API allows, and the result is read back.
    commands.placeCuePlan = function (a) {
        var seq = guardAny(a), tr = getTrack(seq, "A", Number(a.track_index)), results = [], n, frame = Number(seq.timebase) / TPS, prefix = a.label_prefix || "ANMPROBE_CUE|", binName = a.bin || "ANMPROBE";
        for (var z = 0; z < tr.clips.numItems; z++) if (String(tr.clips[z].name).indexOf(prefix) !== 0 && a.target_project) fail("TRACK_NOT_FREE: the target track already holds other clips");
        function placeAtFrame(track, item, sec, fr) {
            var before = track.clips.numItems;
            try { track.overwriteClip(item, sec); } catch (e1) { track.overwriteClip(item, mkTime(sec)); }
            if (track.clips.numItems <= before) return null;
            for (var i = track.clips.numItems - 1; i >= 0; i--) {
                var cc = track.clips[i];
                if (Math.abs(cc.start.seconds - sec) <= fr * 0.51 + 1e-6 && norm(cc.projectItem.getMediaPath()) === norm(item.getMediaPath())) return cc;
            }
            return null;
        }
        function one(q) {
            var res = { cue_id: q.cue_id, placed: false };
            var r = tryGet(function () {
                var start = Math.round(Number(q.start) / frame) * frame, dur = Number(q.duration), off = Number(q.src_offset || 0);
                res.start_requested = start;
                for (var k = 0; k < tr.clips.numItems; k++) {
                    var o = tr.clips[k];
                    if (o.start.seconds < start + dur - 0.001 && o.end.seconds > start + 0.001) { res.reason = "DESTINATION_NOT_EMPTY"; res.other = String(o.name); return; }
                }
                var items = importIfMissing([q.sfx], binName), it = items[norm(q.sfx)];
                setRange(it, off, off + dur);
                // Premiere snaps the start to the frame grid, so ask for a frame-aligned start and look for the new clip within one frame of it.
                var c = placeAtFrame(tr, it, start, frame);
                tryGet(function () { it.clearInPoint(4); it.clearOutPoint(4); });
                if (!c) { res.reason = "OVERWRITE_NO_CLIP"; return; }
                var nm = tryGet(function () { c.name = prefix + q.cue_id; return String(c.name); });
                res.placed = true; res.node_id = String(c.nodeId); res.start = c.start.seconds; res.end = c.end.seconds;
                res.in_point = c.inPoint.seconds; res.out_point = c.outPoint.seconds; res.name = nm.ok ? nm.v : null;
                if (q.gain_db !== undefined && q.gain_db !== null) res.gain = setGain(c, Number(q.gain_db));
            });
            if (!r.ok) { res.reason = res.reason || "ERROR"; res.err = String(r.err); }
            results.push(res);
        }
        for (n = 0; n < a.cues.length; n++) one(a.cues[n]);
        return { results: results, left_on_track: tr.clips.numItems };
    };

    commands.setMute = function (a) {
        var seq = guard(a), tr = getTrack(seq, a.track_kind || "A", Number(a.track_index));
        var r = tryGet(function () { tr.setMute(a.muted ? 1 : 0); });
        var read = tryGet(function () { return !!tr.isMuted(); });
        return { set_ok: r.ok, err: r.ok ? null : r.err, muted_now: read.ok ? read.v : null };
    };

    commands.setDisabled = function (a) {
        var seq = guard(a), c = findClip(seq, a);
        if (!c) fail("CLIP_NOT_FOUND");
        var r = tryGet(function () { c.disabled = !!a.disabled; });
        var read = tryGet(function () { return !!c.disabled; });
        return { set_ok: r.ok, err: r.ok ? null : r.err, disabled_now: read.ok ? read.v : null, node_id: String(c.nodeId) };
    };

    // Performance: build (or extend) a dedicated ANMPROBE_perf sequence with `count` more 1-second clips on V1, a batch at a time.
    commands.buildPerf = function (a) {
        guardProject(a);
        var items = importIfMissing([a.stock], "ANMPROBE"), it = items[norm(a.stock)], seq = null, name = "ANMPROBE_perf";
        for (var i = 0; i < app.project.sequences.numSequences; i++) if (app.project.sequences[i].name === name) seq = app.project.sequences[i];
        if (!seq) {
            app.project.createNewSequenceFromClips(name, [it], findBin(app.project.rootItem, "ANMPROBE"));
            for (var k = 0; k < app.project.sequences.numSequences; k++) if (app.project.sequences[k].name === name) seq = app.project.sequences[k];
            if (!seq) fail("PERF_SEQUENCE_NOT_CREATED");
            app.project.openSequence(seq.sequenceID);
            clearTracks(activeSeq());
        } else if (!activeSeq() || String(activeSeq().name) !== name) app.project.openSequence(seq.sequenceID);
        var s = activeSeq(), v1 = s.videoTracks[0], t0 = now(), added = 0, have = v1.clips.numItems;
        for (var n = 0; n < Number(a.count); n++) {
            var idx = have + n, inSec = (idx * 0.37) % 30;
            setRange(it, inSec, inSec + 1);
            if (placeAt(v1, it, idx)) added++;
        }
        try { it.clearInPoint(4); it.clearOutPoint(4); } catch (e) {}
        return { sequence: name, clips_now: v1.clips.numItems, added: added, elapsed_ms: now() - t0 };
    };

    commands.openSequenceByName = function (a) {
        guardProject(a);
        for (var i = 0; i < app.project.sequences.numSequences; i++) {
            if (app.project.sequences[i].name === a.name) { app.project.openSequence(app.project.sequences[i].sequenceID); return { opened: a.name }; }
        }
        fail("SEQUENCE_NOT_FOUND " + a.name);
    };

    commands.reopenOriginal = function (a) {
        if (!a || !a.path) fail("args.path is required");
        var cur = app.project;
        if (cur && norm(projectPath()) === norm(a.path)) return { state: "already_open" };
        if (cur && projectPath()) { guardProject(a); cur.save(); }
        if (!app.openDocument(a.path, 1, 1, 1)) fail("OPEN_ORIGINAL_FAILED");
        return { state: "opened", path: projectPath() };
    };

    return {
        commands: commands,
        version: VERSION,
        call: function (name, argsJson) {
            try {
                if (!commands.hasOwnProperty(name)) fail("UNKNOWN_COMMAND " + name);
                return stringify({ ok: true, data: commands[name](parse(argsJson)) });
            } catch (e) {
                return stringify({ ok: false, error: String((e && e.message) || e) });
            }
        }
    };
})();
