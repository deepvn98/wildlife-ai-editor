/* A small fake of Premiere's ExtendScript object model, enough to run probe.jsx end to end in tests (no Premiere needed).
 * Protocol: one JSON object per stdin line {"script": "..."}; one JSON reply per line {"value": "..."} or {"error": "..."}.
 * Scripts starting with "__human__:" emulate a person editing the timeline: {"op": "move_track"|"duplicate"|"split"|"speed", ...}.
 * Options (env MOCK_OPTS, JSON): renumber_on_reopen, no_speed, no_move, no_trim, no_qe_razor, name_not_writable.
 */
var vm = require("vm"), fs = require("fs"), readline = require("readline");
var OPTS = JSON.parse(process.env.MOCK_OPTS || "{}");
var TPS = 254016000000, idc = 1000;
function nid() { return "n" + (idc++); }
function norm(p) { return String(p).replace(/\\/g, "/").toLowerCase(); }
function Time() { this._s = 0; }
Object.defineProperty(Time.prototype, "seconds", { get: function () { return this._s; }, set: function (v) { this._s = Number(v); } });
Object.defineProperty(Time.prototype, "ticks", { get: function () { return String(Math.round(this._s * TPS)); } });
function T(s) { var t = new Time(); t._s = s; return t; }
function dur(p) { p = norm(p); return /stock/.test(p) ? 40 : /sfx/.test(p) ? 1 : 30; }

var disk = {}, app = { version: "25.1.0", project: null }, pid = 4000, history = [];
function W() { ctx.__writes = (ctx.__writes || 0) + 1; }
function arrayLike(arr, key) { Object.defineProperty(arr, key, { get: function () { return this.length; } }); return arr; }

function mkProp(name, value) {
    return { displayName: name, _v: value, setValue: function (v) { W(); if (OPTS.level_read_only && name === "Level") return; this._v = v; }, getValue: function () { if (OPTS.no_getvalue && name === "Scale") throw new Error("getValue failed"); return this._v; }, isTimeVarying: function () { return !!OPTS.keyframed && name === "Scale"; },
             getKeys: function () { return (OPTS.keyframed && name === "Scale") ? [1, 2] : []; } };
}
function mkComponents() {
    var comps = [{ matchName: "AE.ADBE Opacity", displayName: "Opacity", props: [mkProp("Opacity", 100), mkProp("Blend Mode", 18)] },
                 { matchName: "AE.ADBE Motion", displayName: "Motion", props: [mkProp("Position", [0.5, 0.5]), mkProp("Scale", 100), mkProp("Rotation", 0)] }];
    if (OPTS.effect) comps.push({ matchName: "AE.ADBE Lumetri", displayName: "Lumetri Color", props: [mkProp("Exposure", 0.2)] });
    return arrayLike(comps.map(function (c) { c.properties = arrayLike(c.props.slice(), "numItems"); return c; }), "numItems");
}
function newItem(path) {
    return { getFootageInterpretation: function () { if (OPTS.no_interpretation) throw new Error("no interpretation"); return { frameRate: OPTS.src_fps || 30 }; }, isSequence: function () { return OPTS.nested ? true : false; }, type: 1, name: path.split("/").pop(), nodeId: nid(), _path: path, inP: 0, outP: dur(path), getMediaPath: function () { return this._path; },
             setInPoint: function (s) { this.inP = Number(s); }, setOutPoint: function (s) { this.outP = Number(s); }, clearInPoint: function () { this.inP = 0; }, clearOutPoint: function () { this.outP = dur(this._path); } };
}
function newTrack(kind, i, seq) {
    var clips = arrayLike([], "numItems");
    var tr = { transitions: { numItems: OPTS.transitions || 0 }, id: i + 1, name: (kind === "A" ? "Audio " : "Video ") + (i + 1), clips: clips, _muted: false, _kind: kind, _seq: seq,
        isMuted: function () { return this._muted; }, setMute: function (n) { W(); this._muted = !!n; }, isLocked: function () { return false; },
        overwriteClip: function (item, at) { W(); addClip(this, item, typeof at === "object" ? at.seconds : Number(at)); } };
    return tr;
}
function addClip(track, item, at) {
    if (OPTS.snap_frames) at = Math.round(at * 25) / 25;   // real Premiere puts clips on the frame grid (25 fps here)
    var len = item.outP - item.inP, end = at + len;
    for (var i = track.clips.length - 1; i >= 0; i--) { var o = track.clips[i]; if (o._s < end - 1e-6 && o._e > at + 1e-6) track.clips.splice(i, 1); }
    track.clips.push(mkClip(track, item, at, end, item.inP, item.outP));
}
function mkClip(track, item, s, e, ip, op) {
    var c = { components: null, nodeId: nid(), _name: item.name, _s: s, _e: e, _in: ip, _out: op, projectItem: item, _dis: false, _speed: 1, _rev: false, type: 1, mediaType: track._kind === "A" ? "Audio" : "Video",
        getSpeed: function () { if (OPTS.no_speed) throw new Error("getSpeed missing"); return this._speed; }, isSpeedReversed: function () { return this._rev; }, isAdjustmentLayer: function () { return false; },
        getLinkedItems: function () { return { numItems: 0 }; }, _track: track,
        remove: function () { W(); var a = this._track.clips; a.splice(a.indexOf(this), 1); },
        move: function (t) { W(); if (OPTS.no_move) throw new Error("move missing"); var d = this._e - this._s; this._s = t.seconds; this._e = t.seconds + d; } };
    c.components = mkComponents();
    if (track._kind === "A" && !OPTS.no_volume) {   // audio clips carry Volume > Level (1 = 0 dB as a linear factor, or 0 = 0 dB when OPTS.level_in_db)
        var vol = { matchName: "AE.ADBE Volume", displayName: "Volume", props: [mkProp("Level", OPTS.level_in_db ? 0 : (OPTS.level_premiere ? 0.17782793939114 : 1))] };
        vol.properties = arrayLike(vol.props.slice(), "numItems");
        c.components.push(vol);
    }
    Object.defineProperty(c, "name", { get: function () { return this._name; }, set: function (v) { W(); if (OPTS.name_not_writable) return; this._name = String(v); } });
    Object.defineProperty(c, "disabled", { get: function () { return this._dis; }, set: function (v) { this._dis = !!v; } });
    Object.defineProperty(c, "start", { get: function () { if (OPTS.bad_start) throw new Error("start unreadable"); return T(this._s); }, set: function (t) { this._s = t.seconds; } });
    Object.defineProperty(c, "end", { get: function () { return T(this._e); }, set: function (t) { this._e = t.seconds; } });
    Object.defineProperty(c, "duration", { get: function () { return T(this._e - this._s); } });
    Object.defineProperty(c, "inPoint", { get: function () { return T(this._in); }, set: function (t) { if (OPTS.no_trim) throw new Error("inPoint read-only"); this._in = t.seconds; } });
    Object.defineProperty(c, "outPoint", { get: function () { return T(this._out); }, set: function (t) { if (OPTS.no_trim) throw new Error("outPoint read-only"); this._out = t.seconds; } });
    return c;
}
function newSeq(name, proj) {
    var s = { name: name, sequenceID: "seq-" + nid(), timebase: String(TPS / 25), frameSizeHorizontal: 1280, frameSizeVertical: 720, end: "0" };
    s.videoTracks = arrayLike([0, 1, 2].map(function (i) { return newTrack("V", i, s); }), "numTracks");
    s.audioTracks = arrayLike([0, 1, 2].map(function (i) { return newTrack("A", i, s); }), "numTracks");
    return s;
}
function newProject(path) {
    var bins = arrayLike([], "numItems");
    var p = { name: path.split("/").pop(), path: path, rootItem: { children: bins, createBin: function (n) { var b = { type: 2, name: n, children: arrayLike([], "numItems") }; bins.push(b); return b; } },
        sequences: arrayLike([], "numSequences"), activeSequence: null,
        importFiles: function (paths, a, bin) { W(); for (var i = 0; i < paths.length; i++) bin.children.push(newItem(norm(paths[i]).replace(/^([a-z]):/, "$1:"))); return true; },
        createNewSequenceFromClips: function (name) { W(); var s = newSeq(name, this); this.sequences.push(s); this.activeSequence = s; s.videoTracks[0].clips.push(mkClip(s.videoTracks[0], newItem("seed"), 0, 1, 0, 1)); return s; },
        openSequence: function (id) { for (var i = 0; i < this.sequences.length; i++) if (this.sequences[i].sequenceID === id) this.activeSequence = this.sequences[i]; },
        save: function () { W(); this._saves = (this._saves || 0) + 1; return true; }, closeDocument: function () { disk[this.path] = this; app.project = null; } };
    return p;
}
app.newProject = function (path) { app.project = newProject(norm(path)); disk[norm(path)] = app.project; return true; };
app.openDocument = function (path) {
    var p = disk[norm(path)];
    if (!p) return false;
    if (OPTS.renumber_on_reopen) p.sequences.forEach(function (s) { [s.videoTracks, s.audioTracks].forEach(function (c) { for (var i = 0; i < c.numTracks; i++) c[i].clips.forEach(function (cl) { cl.nodeId = nid(); }); }); });
    app.project = p; p.activeSequence = null; return true;
};
app.enableQE = function () { ctx.qe = qeObj; };
var qeObj = { project: { getActiveSequence: function () {
    var s = app.project.activeSequence;
    return { getVideoTrackAt: function (i) { return { razor: function (tc) {
        if (OPTS.no_qe_razor) throw new Error("razor missing");
        var p = tc.split(":"), at = +p[0] * 3600 + +p[1] * 60 + +p[2] + +p[3] / 25, tr = s.videoTracks[i];
        for (var k = 0; k < tr.clips.length; k++) { var c = tr.clips[k]; if (c._s < at && c._e > at) { var rest = mkClip(tr, c.projectItem, at, c._e, c._in + (at - c._s), c._out); rest._name = c._name; c._e = at; c._out = c._in + (at - c._s); tr.clips.push(rest); break; } }
    } }; }, addTracks: function (nv, av, na) { var n = (na === undefined) ? 1 : Number(na); if (OPTS.qe_noop) return; for (var q = 0; q < n; q++) { var t = newTrack("A", s.audioTracks.length, s); if (OPTS.qe_top) s.audioTracks.unshift(t); else s.audioTracks.push(t); } } };
} } };

function File(p) { this.p = p; this.exists = fs.existsSync(p); }
File.prototype.open = function () { this.fd = []; }; File.prototype.write = function (t) { this.fd.push(t); }; File.prototype.close = function () { try { fs.writeFileSync(this.p, this.fd.join("")); } catch (e) {} };

var ctx = vm.createContext({ app: app, Time: Time, File: File, ProjectItemType: { BIN: 2, CLIP: 1 }, $: { sleep: function () {}, evalFile: function (p) { return vm.runInContext(fs.readFileSync(p, "utf8"), ctx); } }, console: console });

function human(h) {
    var seq = app.project.activeSequence, tr = seq.videoTracks[h.track || 0], find = function (t) { return t.clips.filter(function (c) { return norm(c.projectItem._path).slice(-h.media.length) === h.media; }); };
    if (h.op === "move_track") { var c = find(tr)[0]; tr.clips.splice(tr.clips.indexOf(c), 1); c._track = seq.videoTracks[h.to]; seq.videoTracks[h.to].clips.push(c); if (h.new_id) c.nodeId = nid(); }
    if (h.op === "duplicate") { var o = find(tr)[0], d = mkClip(tr, o.projectItem, h.at, h.at + (o._e - o._s), o._in, o._out); d._name = o._name; tr.clips.push(d); }
    if (h.op === "split") { var q = find(tr)[0], m = (q._s + q._e) / 2, r = mkClip(tr, q.projectItem, m, q._e, q._in + (m - q._s), q._out); r._name = q._name; q._e = m; tr.clips.push(r); }
    if (h.op === "speed") { var tt = seq.videoTracks[0].clips.filter(function (c) { return Math.abs(c._s - h.at) < 0.3 && /stock_b/.test(c.projectItem._path); })[0]; if (h.speed) tt._speed = h.speed; if (h.reverse) tt._rev = true; }
}


function dumpState() {
    var seq = app.project.activeSequence, out = [];
    [seq.videoTracks, seq.audioTracks].forEach(function (coll) { for (var i = 0; i < coll.numTracks; i++) out.push(coll[i].clips.map(function (c) { return { id: c.nodeId, name: c._name, s: c._s, e: c._e, i: c._in, o: c._out, item: c.projectItem, sp: c._speed, rev: c._rev, dis: c._dis }; })); });
    return out;
}
function loadState(d) {
    var seq = app.project.activeSequence, k = 0;
    [seq.videoTracks, seq.audioTracks].forEach(function (coll) { for (var i = 0; i < coll.numTracks; i++) {
        var tr = coll[i]; tr.clips.length = 0;
        d[k++].forEach(function (x) { var c = mkClip(tr, x.item, x.s, x.e, x.i, x.o); c.nodeId = OPTS.undo_renumbers ? nid() : x.id; c._name = x.name; c._speed = x.sp; c._rev = x.rev; c._dis = x.dis; tr.clips.push(c); });
    } });
}
function renumber() { Object.keys(disk).forEach(function (k) { disk[k].sequences.forEach(function (sq) { [sq.videoTracks, sq.audioTracks].forEach(function (coll) { for (var i = 0; i < coll.numTracks; i++) coll[i].clips.forEach(function (cl) { cl.nodeId = nid(); }); }); }); }); }
function v1sorted() { return app.project.activeSequence.videoTracks[0].clips.slice().sort(function (a, b) { return a._s - b._s; }); }
function overwriteUnder(tr, at, end, keep) {
    tr.clips.slice().forEach(function (o) {
        if (o === keep) return;
        if (o._s >= at && o._e <= end) tr.clips.splice(tr.clips.indexOf(o), 1);
        else if (o._s < at && o._e > at && o._e <= end) { o._out -= (o._e - at); o._e = at; }
        else if (o._s >= at && o._s < end && o._e > end) { o._in += (end - o._s); o._s = end; }
    });
}
function human2(h) {
    var seq = app.project && app.project.activeSequence, v = seq ? seq.videoTracks : null;
    if (h.op === "build") {
        app.newProject(h.path); var p = app.project, sq = p.createNewSequenceFromClips("Main"); sq.videoTracks[0].clips.length = 0; var t = 0;
        for (var i = 0; i < h.n; i++) { var f = h.files[i % h.files.length], it = newItem(f); it.inP = (Math.floor(i / h.files.length) * 5) % 20; it.outP = it.inP + 4; sq.videoTracks[0].clips.push(mkClip(sq.videoTracks[0], it, t, t + 4, it.inP, it.outP)); t += 4; }
        var vo = newItem("c:/x/voice.wav"); sq.audioTracks[0].clips.push(mkClip(sq.audioTracks[0], vo, 0, t, 0, t)); return;
    }
    if (h.op === "undo") { loadState(history.pop()); return; }
    if (h.op === "reopen") { var path = app.project.path; app.project.closeDocument(); if (OPTS.renumber_on_reopen) renumber(); app.openDocument(path); return; }
    if (h.op === "open_sequence") { app.project.activeSequence = app.project.sequences[0]; return; }
    if (h.op === "restart") { app.project = null; pid += 1; if (OPTS.renumber_on_restart) renumber(); return; }
    if (h.op === "open_project") { app.openDocument(h.path); return; }
    history.push(dumpState());
    var c = v1sorted()[h.idx];
    if (h.op === "add_clip") { var tr0 = v[h.track], it0 = newItem(h.file), ln = h.len || 4; it0.inP = h.in || 0; it0.outP = it0.inP + ln; overwriteUnder(tr0, h.at, h.at + ln); tr0.clips.push(mkClip(tr0, it0, h.at, h.at + ln, it0.inP, it0.outP)); }
    if (h.op === "delete") { var dl = c._e - c._s, ds = c._s; c._track.clips.splice(c._track.clips.indexOf(c), 1); if (h.ripple) c._track.clips.forEach(function (o) { if (o._s >= ds) { o._s -= dl; o._e -= dl; } }); }
    if (h.op === "replace") {
        var it1 = newItem(h.file), tr1 = c._track, s1 = c._s, e1 = c._e; it1.inP = 0; it1.outP = e1 - s1;
        if (h.reuse_id) { c.projectItem = it1; c._name = it1.name; c._in = 0; c._out = it1.outP; }
        else { tr1.clips.splice(tr1.clips.indexOf(c), 1); tr1.clips.push(mkClip(tr1, it1, s1, e1, 0, it1.outP)); }
    }
    if (h.op === "move") { var d = c._e - c._s; c._s = h.to; c._e = h.to + d; if (OPTS.move_renumbers) c.nodeId = nid(); }
    if (h.op === "trim") { c._in += h.delta; c._s += h.delta; }
    if (h.op === "to_track") { c._track.clips.splice(c._track.clips.indexOf(c), 1); c._track = v[h.track]; v[h.track].clips.push(c); }
    if (h.op === "alt_drag" || h.op === "paste") { var d2 = mkClip(v[h.track], c.projectItem, h.at === undefined ? c._s : h.at, (h.at === undefined ? c._s : h.at) + (c._e - c._s), c._in, c._out); d2._name = c._name; if (OPTS.copy_keeps_id) d2.nodeId = c.nodeId; v[h.track].clips.push(d2); }
    if (h.op === "paste_over") {  // paste onto the SAME track at `at`: Premiere overwrites what lies under the new clip (left overlap trims the neighbour's end; full cover deletes it)
        var tr = v[h.track], len = c._e - c._s, at = h.at, end = at + len;
        tr.clips.slice().forEach(function (o) {
            if (o._s >= at && o._e <= end) tr.clips.splice(tr.clips.indexOf(o), 1);
            else if (o._s < at && o._e > at && o._e <= end) { o._out -= (o._e - at); o._e = at; }
            else if (o._s >= at && o._s < end && o._e > end) { o._in += (end - o._s); o._s = end; }
        });
        var d3 = mkClip(tr, c.projectItem, at, end, c._in, c._out); d3._name = c._name; tr.clips.push(d3);
    }
    if (h.op === "split") { var m = (c._s + c._e) / 2, mi = c._in + (m - c._s), r = mkClip(c._track, c.projectItem, m, c._e, mi, c._out); r._name = c._name; if (OPTS.split_keeps_id_on_both) r.nodeId = c.nodeId; if (OPTS.split_loses_id) c.nodeId = nid(); c._e = m; c._out = mi; c._track.clips.push(r); }
    if (h.op === "speed") { c._speed = h.speed; c._e = c._s + (c._e - c._s) / h.speed; }
    if (h.op === "reverse") { c._rev = true; }
}

readline.createInterface({ input: process.stdin }).on("line", function (line) {
    var req = JSON.parse(line), out;
    try {
        if (req.script.indexOf("__human__:") === 0) { var hh = JSON.parse(req.script.slice(10)); if (["move_track", "duplicate", "split", "speed"].indexOf(hh.op) >= 0 && !hh.v2) human(hh); else human2(hh); out = { value: "ok" }; }
        else if (req.script === "__pid__") { out = { value: String(pid) }; }
        else if (req.script === "__writes__") { out = { value: String(ctx.__writes || 0) }; }
        else if (req.script === "__restart__") { app.project = null; out = { value: "ok" }; }
        else if (req.script.indexOf("__openproject__:") === 0) { app.openDocument(req.script.slice(16)); out = { value: "ok" }; }
        else out = { value: String(vm.runInContext(req.script, ctx)) };
    } catch (e) { out = { error: String(e && e.message || e) }; }
    process.stdout.write(JSON.stringify(out) + "\n");
});
