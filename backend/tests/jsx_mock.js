// Runs anm-premiere-panel/jsx/premiere.jsx against a small in-memory fake of Premiere's scripting objects and prints the result of buildSequence.
// usage: node jsx_mock.js <path to premiere.jsx> <scenario.json>
// scenario: { existing: [paths already in the project bin], refresh: true|false, payload: {...buildSequence args} }
var fs = require("fs");
var vm = require("vm");

var scenario = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
var calls = { importFiles: [], refresh: [], scales: [], seedPaths: [] };

function mkItem(path) {
    var item = {
        type: "CLIP", name: path.split(/[\\/]/).pop(), _in: 0, _out: 10,
        getMediaPath: function () { return path; },
        setInPoint: function (s) { item._in = Number(s); }, setOutPoint: function (s) { item._out = Number(s); },
        clearInPoint: function () { item._in = 0; }, clearOutPoint: function () { item._out = 10; },
        getInPoint: function () { return { seconds: item._in }; }, getOutPoint: function () { return { seconds: item._out }; }
    };
    if (scenario.refresh) item.refreshMedia = function () { calls.refresh.push(path); };
    return item;
}
function coll(arr) { var c = { _a: arr }; Object.defineProperty(c, "numItems", { get: function () { return arr.length; } }); return new Proxy(c, { get: function (t, k) { return k in t ? t[k] : (/^\d+$/.test(String(k)) ? arr[Number(k)] : undefined); } }); }

var binItems = [];
var bin = { type: "BIN", name: "ANM Auto Edit", children: coll(binItems), createBin: function () { return bin; } };
var root = { children: coll([bin]), createBin: function () { return bin; } };
scenario.existing.forEach(function (p) { binItems.push(mkItem(p)); });

function track() {
    var clips = [];
    var t = { clips: coll(clips), overwriteClip: function (item, sec) {
        // like Premiere, a clip can come out a little shorter than asked (the Out point is cut on the source's own frame grid): scenario.shorten seconds
        var scale = { matchName: "ADBE Scale", displayName: "Scale", _v: 100, setValue: function (v) { scale._v = Number(v); calls.scales.push({ path: item.getMediaPath(), value: Number(v) }); }, getValue: function () { return scale._v; } };
        var motion = { matchName: "AE.ADBE Motion", displayName: "Motion", properties: coll([{ matchName: "ADBE Position", displayName: "Position" }, scale]) };
        var clip = { start: { seconds: sec }, _end: { seconds: sec + (item._out - item._in) - (scenario.shorten || 0) }, projectItem: item, components: coll([motion]), remove: function () { clips.splice(clips.indexOf(this), 1); } };
        Object.defineProperty(clip, "end", { get: function () { return clip._end; }, set: function (t) { if (scenario.noTrim) throw new Error("end is read only"); clip._end = { seconds: t.seconds }; } });
        clips.push(clip);
    }, isMuted: function () { return false; } };
    return t;
}
function tracks() { var arr = [track()]; var c = { numTracks: 1 }; c[0] = arr[0]; return c; }

var sequences = [];
var project = {
    name: "p.prproj", rootItem: root, sequences: { get numSequences() { return sequences.length; } },
    importFiles: function (paths) { calls.importFiles.push(paths.slice()); paths.forEach(function (p) { binItems.push(mkItem(p)); }); return true; },
    createNewSequenceFromClips: function (name, items) {
        calls.seedPaths.push(items[0].getMediaPath());
        var s = { name: name, sequenceID: "id" + sequences.length, frameSizeHorizontal: (scenario.seqSize || [1920, 1080])[0], frameSizeVertical: (scenario.seqSize || [1920, 1080])[1], videoTracks: tracks(), audioTracks: tracks(), markers: { numMarkers: 0, createMarker: function (t) { return { setColorByIndex: function () {} }; } } };
        s.videoTracks[0].overwriteClip(items[0], 0); s.audioTracks[0].overwriteClip(items[0], 0);
        sequences.push(s); project.activeSequence = s;
    },
    openSequence: function (id) { project.activeSequence = sequences.filter(function (s) { return s.sequenceID === id; })[0]; },
    activeSequence: null, save: function () {}
};
Object.defineProperty(project.sequences, "0", { get: function () { return sequences[0]; } });
sequences.__defineGetter__ && null;

var ctx = {
    app: { project: project, version: "25.1" }, $: { sleep: function () {} }, ProjectItemType: { BIN: "BIN", CLIP: "CLIP" },
    Time: function () { this.seconds = 0; }, File: function () {}, Folder: function () {}, console: console
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
// sequences[i] lookups by index
var origSeqs = project.sequences;
project.sequences = new Proxy(origSeqs, { get: function (t, k) { return /^\d+$/.test(String(k)) ? sequences[Number(k)] : t[k]; } });

var out = vm.runInContext("ANM.call('buildSequence', " + JSON.stringify(JSON.stringify(scenario.payload)) + ")", ctx);
console.log(JSON.stringify({ result: JSON.parse(out), calls: calls }));
