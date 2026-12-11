// AirPen: ECE2002 project presentation, version 2.
// Structured pptxgenjs deck (theme, layouts, placeholders, sections, notes) that also writes plan.json:
// the transition and the automatic entrance builds of every slide, applied by post2.py.
// Motion design: Morph "camera" moves. Objects named "!!x" on neighbouring slides are matched by Morph;
// copies placed just outside the slide make visuals fly in from the right and out to the left, and the
// "!!core" shape zooms from the hidden layer to full screen, shrinks into the accuracy bar and zooms again.
const fs = require("fs");
const pptxgen = require("pptxgenjs");
const SKILL = "/root/.claude/skills/synced/d477eba1-0dd7-4a27-8e47-319a3b7eb02f_a2ca576a-d0ce-47ef-9569-2412f0092e71/pptx";
const { applyTheme } = require(SKILL + "/scripts/apply_theme.js");
const geo = require("/home/claude/deck/figs/geo.json");
const FIG = "/home/claude/deck/figs/";
const OUT = process.argv[2] || "/home/claude/deck/out/raw.pptx";
const PLAN_OUT = process.argv[3] || "/home/claude/deck/out/plan.json";

const THEME = {
  name: "AirPen", headFontFace: "Bahnschrift SemiBold", bodyFontFace: "Bahnschrift",
  colors: {
    dk1: "111318", lt1: "F9FAFB", dk2: "5B6270", lt2: "EEF0F3",
    accent1: "E11D48", accent2: "3D5A80", accent3: "A3A9B4", accent4: "D9DDE3", accent5: "F43F5E", accent6: "8B919C",
    hlink: "E11D48", folHlink: "5B6270",
  },
};
const DARK_SURFACE = "1B1E25", DARK_LINE = "2C3039";
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";
pres.title = "AirPen: recognising digits written in the air with a spiking neural network on the PYNQ-Z2";
pres.author = "Saikarthik Ramakrishnan, Sai Hithesh B, Siddhartha Sen Gupta, Srihitha Rayasam";
pres.subject = "ECE2002 course project";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;
const ML = 0.65, MR = 12.683, CW = MR - ML, SW = 13.333, SH = 7.5, OFF = 14;   // OFF: shift that puts a copy outside the slide
const LIGHT = "Bahnschrift Light", SEMI = "Bahnschrift SemiBold", REG = "Bahnschrift";

// ---------------- layouts: only the title placeholder; brand and page number are slide objects so they can morph ----------------
const titlePh = (color) => ({ placeholder: { options: { name: "title", type: "title", x: ML, y: 0.48, w: CW, h: 1.12, fontSize: 32, color, valign: "top", margin: 0, align: "left", lineSpacingMultiple: 0.98 }, text: "" } });
pres.defineSlideMaster({ title: "TITLE_DARK", background: { color: THEME.colors.dk1 }, objects: [] });
pres.defineSlideMaster({ title: "CONTENT_LIGHT", background: { color: THEME.colors.lt1 }, objects: [titlePh(C.text1)] });
pres.defineSlideMaster({ title: "CONTENT_DARK", background: { color: THEME.colors.dk1 }, objects: [titlePh(C.background1)] });

// ---------------- helpers ----------------
const PLAN = { slides: [] };
let uid = 0;
const nm = (n) => n || `el${++uid}`;
const NB = (t) => t.replace(/(\d) (g|°\/s|ns|MHz|Hz|ms|µs|W|s|KB)(?=[\s,.;:)]|$)/g, "$1 $2");
function T(s, text, o) {
  text = typeof text === "string" ? NB(text) : text.map((r) => ({ text: NB(r.text), options: r.options }));
  s.addText(text, Object.assign({ isTextBox: true, margin: 0, valign: "top", align: "left", fontSize: 16, color: C.text1 }, o, { objectName: nm(o.name) }));
}
function R(s, o) {
  const opt = { x: o.x, y: o.y, w: o.w, h: o.h, objectName: nm(o.name) };
  opt.fill = o.fill ? { color: o.fill, transparency: o.ft || 0 } : { type: "none" };
  opt.line = o.line ? { color: o.line, width: o.lw || 0.75 } : { type: "none" };
  s.addShape(pres.shapes.RECTANGLE, opt);
}
function L(s, x1, y1, x2, y2, o = {}) {
  const opt = { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1),
    line: { color: o.color || C.accent4, width: o.width || 0.75 }, objectName: nm(o.name) };
  if (o.arrow) opt.line.endArrowType = "triangle";
  s.addShape(pres.shapes.LINE, opt);
}
const run = (text, o = {}) => ({ text, options: o });
function slide(master, section, transition) {
  const s = pres.addSlide({ masterName: master, sectionTitle: section });
  PLAN.slides.push({ transition, builds: [] });
  return s;
}
const builds = (steps) => { PLAN.slides[PLAN.slides.length - 1].builds = steps; };
// one build step = effects that start together; fx: fade | float | zoom | wipeLeft | wipeUp
const fx = (names, f, dur, delay = 0) => ({ names: [].concat(names), fx: f, dur, delay });
const stagger = (groups, f, dur, gap) => groups.map((g, i) => fx(g, f, dur, i * gap));
function chrome(s, n, dark) {   // brand + page number, identical on every content slide so Morph keeps them still
  T(s, "AirPen", { x: ML, y: 7.0, w: 2.0, h: 0.26, fontSize: 11, color: C.accent6, fontFace: REG, valign: "middle", name: "!!brand" });
  T(s, String(n), { x: MR - 0.8, y: 7.0, w: 0.8, h: 0.26, fontSize: 11, color: C.accent6, align: "right", valign: "middle", name: "!!num" });
}
const fullCore = (s) => R(s, { x: 0, y: 0, w: SW, h: SH, fill: C.text1, name: "!!core" });

// ---------------- the visuals that travel between slides (dx moves a copy outside the slide) ----------------
const HERO = { x: MR - geo.hero.w, y: 0.62, w: geo.hero.w, h: geo.hero.h };
const PHOTO = { x: 7.0, y: 2.0, w: 6.333, h: 4.75 };
const TRACE = { x: 1.65, y: 2.38, w: geo.enc.w, h: geo.enc.h };
const RASTER = { x: 1.65, y: 5.3, w: geo.raster12.w, h: geo.raster12.h };
const BIG88 = { x: 8.71, y: 1.92, w: 3.97, h: 1.25 };
const MEM = { x: ML, y: 2.3, w: geo.mem.w, h: geo.mem.h };
const HEAT = { x: ML, y: 2.45, w: geo.weights.w, h: geo.weights.h };
const DASH_W = 7.65, DASH = { x: ML, y: 2.05, w: DASH_W, h: DASH_W * 1620 / 2880 };
const V = {
  hero: (s, dx = 0) => s.addImage({ path: FIG + "hero.png", x: HERO.x + dx, y: HERO.y, w: HERO.w, h: HERO.h, objectName: "!!hero", altText: "Spike activity of one real recording of the digit 7: pen movement, input spikes, hidden neurons and output neurons over 3 seconds" }),
  photo: (s, dx = 0) => s.addImage({ path: FIG + "board.jpg", x: PHOTO.x + dx, y: PHOTO.y, w: PHOTO.w, h: PHOTO.h, objectName: "!!photo", altText: "Our PYNQ-Z2 board with the MPU6050 motion sensor connected" }),
  trace: (s, dx = 0) => s.addImage({ path: FIG + "enc_trace.png", x: TRACE.x + dx, y: TRACE.y, w: TRACE.w, h: TRACE.h, objectName: "!!trace", altText: "Sensor reading, the reference staircase and the up and down spikes" }),
  raster: (s, dx = 0) => s.addImage({ path: FIG + "enc_raster.png", x: RASTER.x + dx, y: RASTER.y, w: RASTER.w, h: RASTER.h, objectName: "!!raster", altText: "Spikes on all 12 inputs over three seconds" }),
  big88: (s, dx = 0) => T(s, [run("88", { fontSize: 88 }), run("%", { fontSize: 44 })], { x: BIG88.x + dx, y: BIG88.y, w: BIG88.w, h: BIG88.h, fontFace: LIGHT, color: C.accent1, charSpacing: -1, valign: "bottom", name: "!!big88" }),
  mem: (s, dx = 0) => s.addImage({ path: FIG + "membrane.png", x: MEM.x + dx, y: MEM.y, w: MEM.w, h: MEM.h, objectName: "!!mem", altText: "One hidden neuron filling up, leaking and firing five times while the digit 7 is written" }),
  heat: (s, dx = 0, box = HEAT) => s.addImage({ path: FIG + "weights.png", x: box.x + dx, y: box.y, w: box.w, h: box.h, objectName: "!!heat", altText: "The trained connection weights of the network" }),
  dash: (s, dx = 0) => s.addImage({ path: FIG + "dashboard.png", x: DASH.x + dx, y: DASH.y, w: DASH.w, h: DASH.h, objectName: "!!dash", altText: "The AirPen dashboard after a recorded 7: the answer, the votes, the network and the spikes" }),
};

// =====================================================================================
// 1. Title
// =====================================================================================
pres.addSection({ title: "Introduction" });
let s = slide("TITLE_DARK", "Introduction", { type: "fadeBlack" });
T(s, "ECE2002 Course Project  ·  27 November 2026", { x: ML, y: 0.62, w: 5.8, h: 0.3, fontSize: 14, color: C.accent3, name: "kicker" });
T(s, "AirPen", { x: ML, y: 1.95, w: 5.9, h: 1.3, fontSize: 80, fontFace: SEMI, color: C.background1, name: "!!brand" });
T(s, "We recognise digits written in the air using a spiking neural network on the PYNQ-Z2 FPGA.", { x: ML, y: 3.42, w: 5.55, h: 1.45, fontSize: 22, fontFace: LIGHT, color: C.accent4, lineSpacingMultiple: 1.08, name: "subtitle" });
const team = [["Saikarthik Ramakrishnan", "2510110389"], ["Sai Hithesh B", "2510110387"], ["Siddhartha Sen Gupta", "2510110445"], ["Srihitha Rayasam", "2510110453"]];
T(s, team.map((t, i) => run(t[0], { breakLine: i < 3 })), { x: ML, y: 5.2, w: 3.3, h: 1.3, fontSize: 15, color: C.background1, lineSpacingMultiple: 1.25, name: "team" });
T(s, team.map((t, i) => run(t[1], { breakLine: i < 3 })), { x: 4.0, y: 5.2, w: 1.6, h: 1.3, fontSize: 15, color: C.accent3, lineSpacingMultiple: 1.25, name: "rolls" });
V.hero(s);
{
  const b = geo.hero.bands, lab = [["motion", "Pen movement"], ["input", "Input spikes"], ["hidden", "Hidden neurons"], ["output", "Output neurons"]];
  lab.forEach(([k, t]) => T(s, t, { x: HERO.x, y: HERO.y + b[k][0] - 0.27, w: 3.0, h: 0.22, fontSize: 12, color: C.accent6, name: "hl_" + k }));
  T(s, "The neuron for 7 fires the most.", { x: MR - 3.2, y: HERO.y + b.output[0] - 0.27, w: 3.2, h: 0.22, fontSize: 12, fontFace: SEMI, color: C.accent5, align: "right", name: "herowin" });
  T(s, "0 s", { x: HERO.x, y: HERO.y + HERO.h + 0.04, w: 0.6, h: 0.22, fontSize: 11, color: C.accent6, name: "t0" });
  T(s, "3 s", { x: MR - 0.6, y: HERO.y + HERO.h + 0.04, w: 0.6, h: 0.22, fontSize: 11, color: C.accent6, align: "right", name: "t3" });
}
V.photo(s, OFF);                                   // waits outside the slide, flies in on the next one
builds([
  [fx("kicker", "fade", 500)],
  [fx("!!brand", "zoom", 700)],
  [fx("subtitle", "float", 600), fx(["team", "rolls"], "float", 600, 250)],
  [fx("!!hero", "wipeLeft", 1600), ...stagger(["hl_motion", "hl_input", "hl_hidden", "hl_output"], "fade", 400, 300), fx(["t0", "t3"], "fade", 400, 1200)],
  [fx("herowin", "float", 500)],
]);
s.addNotes(
`About 20 seconds. The whole talk takes about 8 minutes, including a one-minute demo on slide 9.
The slides animate on their own. Click once to move to the next slide.

Hello everyone. Our project is called AirPen.
You hold a small motion sensor like a pen and write a digit in the air. A spiking neural network on the PYNQ-Z2 board works out which digit you wrote.
The picture on the right is real data from one recording of the digit 7. At the top is the movement of the pen. Below it are the spikes, then the hidden neurons that fired, and at the bottom the ten output neurons.
The neuron for 7 fires the most, so the answer is 7. The rest of the talk explains each of these steps.`);

// =====================================================================================
// 2. System
// =====================================================================================
s = slide("CONTENT_LIGHT", "Introduction", { type: "morph", dur: 1200 });
s.addText("We built a complete system, from the sensor pen to the live dashboard.", { placeholder: "title" });
V.hero(s, -OFF);                                   // the title art leaves to the left
V.photo(s);
T(s, "Our PYNQ-Z2 board with the motion sensor connected.", { x: PHOTO.x, y: PHOTO.y + PHOTO.h + 0.05, w: 5.5, h: 0.2, fontSize: 11, color: C.accent6, name: "photocap" });
{
  const rows = [
    ["Pen", "An MPU6050 sensor on the pen measures its movement 50 times a second."],
    ["Processor", "The board's processor records three seconds once the pen starts moving."],
    ["FPGA", "Our spiking network turns the movement into spikes and picks the digit."],
    ["Laptop", "A live dashboard shows the movement, the spikes and the answer."],
  ];
  rows.forEach(([a, b], i) => {
    const y = 2.25 + i * 1.12;
    if (i > 0) L(s, ML, y - 0.2, 6.45, y - 0.2, { color: C.accent4, name: "sr" + i });
    T(s, a, { x: ML, y, w: 1.5, h: 0.34, fontSize: 19, fontFace: SEMI, color: C.text1, name: "sk" + i });
    T(s, b, { x: 2.25, y: y + 0.03, w: 4.2, h: 0.8, fontSize: 16, color: C.text2, lineSpacingMultiple: 1.1, name: "sv" + i });
  });
}
V.trace(s, OFF); V.raster(s, OFF); V.big88(s, OFF);  // next slide's visuals wait on the right
chrome(s, 2);
builds([
  stagger([["sk0", "sv0"], ["sr1", "sk1", "sv1"], ["sr2", "sk2", "sv2"], ["sr3", "sk3", "sv3"]], "float", 500, 180),
  [fx("photocap", "fade", 400)],
]);
s.addNotes(
`About 40 seconds.
Here is the whole system.
On the pen we have an MPU6050 sensor. It measures how the pen moves and turns, 50 times every second.
The PYNQ-Z2 board has two parts on one chip: a normal processor, and the FPGA, which is hardware that we design ourselves.
The processor records three seconds of movement as soon as the pen starts moving.
The FPGA runs our spiking neural network and picks the digit.
Finally, a dashboard on the laptop shows everything live. The photo shows our actual board with the sensor connected.`);

// =====================================================================================
// 3. Encoding
// =====================================================================================
pres.addSection({ title: "Design" });
s = slide("CONTENT_LIGHT", "Design", { type: "morph", dur: 1000 });
s.addText("The sensor signal is turned into spikes only when the pen moves.", { placeholder: "title" });
V.photo(s, -OFF);
V.trace(s); V.raster(s); V.big88(s);
{
  const e = geo.enc;
  T(s, "Rotation of the pen while writing a 7.", { x: TRACE.x, y: 2.05, w: 4.0, h: 0.24, fontSize: 12, color: C.text2, name: "enccap" });
  T(s, [run("Sensor reading", { color: C.text1, fontFace: SEMI }), run("     "), run("Reference", { color: C.accent1, fontFace: SEMI })], { x: TRACE.x + TRACE.w - 3.0, y: 2.05, w: 3.0, h: 0.24, fontSize: 12, align: "right", name: "enclegend" });
  T(s, "Up", { x: ML, y: TRACE.y + e.up_row[0] + 0.05, w: 0.85, h: 0.22, fontSize: 13, fontFace: SEMI, color: C.text2, align: "right", name: "uplab" });
  T(s, "Down", { x: ML, y: TRACE.y + e.dn_row[0] + 0.05, w: 0.85, h: 0.22, fontSize: 13, fontFace: SEMI, color: C.text2, align: "right", name: "dnlab" });
  T(s, "All 12 inputs over three seconds.", { x: RASTER.x, y: RASTER.y - 0.3, w: 4.0, h: 0.24, fontSize: 12, color: C.text2, name: "rastcap" });
  T(s, "Movement", { x: ML - 0.1, y: RASTER.y + RASTER.h * 0.25 - 0.11, w: 0.95, h: 0.22, fontSize: 12, color: C.text2, align: "right", name: "accl" });
  T(s, "Rotation", { x: ML - 0.1, y: RASTER.y + RASTER.h * 0.75 - 0.11, w: 0.95, h: 0.22, fontSize: 12, color: C.text2, align: "right", name: "gyrl" });
  const RX = 8.75, RW = MR - RX;
  T(s, "of the input is silent on average.", { x: RX, y: 3.3, w: RW, h: 0.3, fontSize: 16, color: C.text2, name: "b88lab" });
  L(s, RX, 3.92, MR, 3.92, { color: C.accent4, name: "encrule" });
  const facts = [
    "A spike is sent when the reading rises or falls by more than a small step.",
    "Each of the six motion axes has an up wire and a down wire, giving 12 inputs.",
    "A pen that is held still sends no spikes at all.",
  ];
  facts.forEach((t, i) => T(s, t, { x: RX, y: 4.12 + i * 0.86, w: RW, h: 0.62, fontSize: 15, color: C.text1, lineSpacingMultiple: 1.08, name: "ef" + i }));
}
V.mem(s, OFF);
chrome(s, 3);
builds([
  [fx(["enccap", "enclegend", "uplab", "dnlab"], "fade", 400), fx(["rastcap", "accl", "gyrl"], "fade", 400, 200)],
  [fx("b88lab", "float", 500)],
  stagger(["ef0", "ef1", "ef2"], "float", 500, 200),
]);
s.addNotes(
`About 45 seconds.
A spiking neural network works with spikes, which are short on-or-off signals. So first we turn the sensor reading into spikes.
The black line is the sensor reading. The red staircase is a reference value.
Whenever the reading moves up or down by more than a small step from the reference, we send a spike, and the reference catches up. That is why the staircase follows the line.
Each of the six motion axes has one wire for going up and one for going down, so the network gets twelve inputs. The bottom picture shows all twelve.
The nice part is that a still pen sends no spikes. On average 88 percent of the input is silent, so most of the time there is nothing to compute.`);

// =====================================================================================
// 4. Neurons
// =====================================================================================
s = slide("CONTENT_LIGHT", "Design", { type: "morph", dur: 1000 });
s.addText("Each neuron adds up incoming spikes and fires when the total crosses a threshold.", { placeholder: "title" });
V.trace(s, -OFF); V.raster(s, -OFF); V.big88(s, -OFF);
V.mem(s);
{
  const m = geo.mem;
  T(s, "Spikes out", { x: MEM.x, y: MEM.y + 0.07, w: 1.3, h: 0.22, fontSize: 12, color: C.text2, name: "memspk" });
  T(s, "Threshold", { x: MEM.x + MEM.w - 1.6, y: MEM.y + m.theta_y_from_top - 0.28, w: 1.6, h: 0.22, fontSize: 12, color: C.text2, align: "right", name: "memth" });
  T(s, "One hidden neuron while the digit 7 is written.", { x: MEM.x, y: MEM.y + MEM.h + 0.04, w: 5.0, h: 0.22, fontSize: 12, color: C.text2, name: "memcap" });
  const rules = [["Leak", "The total shrinks a little at every step."], ["Add", "Each spike adds the weight of its connection."], ["Fire", "Past the threshold, the neuron fires and resets."]];
  const bw = (MEM.w - 0.5) / 3;
  rules.forEach(([a, d], i) => {
    const x = MEM.x + i * (bw + 0.25);
    T(s, a, { x, y: 5.3, w: bw, h: 0.3, fontSize: 16, fontFace: SEMI, color: C.accent1, name: "rk" + i });
    T(s, d, { x, y: 5.64, w: bw, h: 0.62, fontSize: 15, color: C.text1, lineSpacingMultiple: 1.08, name: "rd" + i });
  });
  const RX = 8.75, RW = MR - RX;
  [["12", "inputs"], ["128", "hidden neurons"], ["10", "outputs"]].forEach(([n, l], i) => {
    const x = RX + i * 1.33;
    T(s, n, { x, y: 2.15, w: 1.25, h: 0.6, fontSize: 36, fontFace: LIGHT, color: C.text1, name: "sz" + i });
    T(s, l, { x, y: 2.8, w: 1.3, h: 0.24, fontSize: 13, color: C.text2, name: "szl" + i });
  });
  L(s, RX, 3.35, MR, 3.35, { color: C.accent4, name: "vrule" });
  T(s, "Output spikes for each digit.", { x: RX, y: 3.55, w: RW, h: 0.24, fontSize: 13, color: C.text2, name: "vcap" });
  const counts = geo.counts, base = 5.75, maxH = 1.35, bwid = 0.25, gapb = (RW - 10 * bwid) / 9, mx = Math.max(...counts);
  counts.forEach((c, d) => {
    const x = RX + d * (bwid + gapb), h = maxH * c / mx, win = d === geo.pred;
    R(s, { x, y: base - h, w: bwid, h, fill: win ? C.accent1 : C.accent4, name: "vb" + d });
    T(s, String(c), { x: x - 0.15, y: base - h - 0.25, w: bwid + 0.3, h: 0.22, fontSize: 11, color: win ? C.accent1 : C.accent6, align: "center", fontFace: win ? SEMI : REG, name: "vc" + d });
    T(s, String(d), { x: x - 0.15, y: base + 0.07, w: bwid + 0.3, h: 0.26, fontSize: 14, color: win ? C.accent1 : C.text2, align: "center", fontFace: win ? SEMI : REG, name: "vd" + d });
  });
  T(s, "The neuron for 7 fires 53 times, more than any other, so the answer is 7.", { x: RX, y: 6.2, w: RW, h: 0.55, fontSize: 14, color: C.text1, lineSpacingMultiple: 1.05, name: "vans" });
}
V.heat(s, OFF);
chrome(s, 4);
builds([
  [fx(["memspk", "memth", "memcap"], "fade", 400)],
  stagger([["rk0", "rd0"], ["rk1", "rd1"], ["rk2", "rd2"]], "float", 500, 200),
  stagger([["sz0", "szl0"], ["sz1", "szl1"], ["sz2", "szl2"]], "float", 450, 120).concat([fx(["vrule", "vcap"], "fade", 400, 300)]),
  Array.from({ length: 10 }, (_, d) => fx(["vb" + d], "wipeUp", 450, d * 70)).concat(Array.from({ length: 10 }, (_, d) => fx(["vc" + d, "vd" + d], "fade", 300, d * 70 + 150))),
  [fx("vans", "float", 500)],
]);
s.addNotes(
`About 45 seconds.
The network has 12 inputs, 128 hidden neurons and 10 output neurons, one for each digit.
Think of each neuron as a leaky bucket. Every incoming spike pours some water in, and the connection's weight decides how much. The bucket also leaks a little all the time. When the water crosses a line, the threshold, the neuron fires a spike and the level drops back.
The red line is a real hidden neuron while the digit 7 is written. You can see it fill up, leak and fire five times.
At the end we count how often each output neuron fired. Here the neuron for 7 fired 53 times, more than any other, so the answer is 7.`);

// =====================================================================================
// 5. Training
// =====================================================================================
s = slide("CONTENT_LIGHT", "Design", { type: "morph", dur: 1000 });
s.addText("We trained the network on 155 digits written by one team member.", { placeholder: "title" });
V.mem(s, -OFF);
V.heat(s);
{
  const w = geo.weights;
  T(s, "Input to hidden connections", { x: HEAT.x, y: HEAT.y - 0.3, w: 3.4, h: 0.24, fontSize: 12, color: C.text2, name: "w1cap" });
  T(s, [run("Holds back", { color: C.accent2, fontFace: SEMI }), run("     "), run("Pushes to fire", { color: C.accent1, fontFace: SEMI })], { x: HEAT.x + HEAT.w - 3.2, y: HEAT.y - 0.3, w: 3.2, h: 0.24, fontSize: 12, align: "right", name: "wkey" });
  T(s, "Hidden to output connections", { x: HEAT.x, y: HEAT.y + w.h1 + 0.1, w: 3.4, h: 0.22, fontSize: 12, color: C.text2, name: "w2cap" });
  const b = w.digit_col_bounds;
  for (let d = 0; d < 10; d++) {
    const cx = HEAT.x + HEAT.w * ((b[d] + b[d + 1]) / 2) / 128;
    T(s, String(d), { x: cx - 0.2, y: HEAT.y + HEAT.h + 0.06, w: 0.4, h: 0.22, fontSize: 12, color: C.text2, align: "center", name: "wd" + d });
  }
  T(s, "Each column is one hidden neuron. In the lower picture, each group of neurons supports its own digit.", { x: HEAT.x, y: HEAT.y + HEAT.h + 0.42, w: HEAT.w, h: 0.55, fontSize: 13, color: C.text2, lineSpacingMultiple: 1.05, name: "wcap" });
  const RX = 8.75, RW = MR - RX;
  const facts = [
    ["Data", "Each digit was written 13 to 22 times, for three seconds each."],
    ["Training", "The network learned on a laptop with the snnTorch library."],
    ["Variety", "We randomly shifted, stretched and tilted the recordings during training."],
    ["8-bit weights", "Every weight was rounded to an 8-bit whole number for the FPGA."],
    ["Same answers", "The FPGA gives exactly the same answers as the trained model."],
  ];
  facts.forEach(([a, t], i) => {
    const y = 2.05 + i * 0.9;
    T(s, a, { x: RX, y, w: RW, h: 0.26, fontSize: 15, fontFace: SEMI, color: C.text1, name: "tk" + i });
    T(s, t, { x: RX, y: y + 0.29, w: RW, h: 0.5, fontSize: 14, color: C.text2, lineSpacingMultiple: 1.05, name: "tv" + i });
  });
}
chrome(s, 5);
builds([
  [fx(["w1cap", "wkey", "w2cap"], "fade", 400), fx(Array.from({ length: 10 }, (_, d) => "wd" + d), "fade", 400, 150)],
  stagger([["tk0", "tv0"], ["tk1", "tv1"], ["tk2", "tv2"], ["tk3", "tv3"], ["tk4", "tv4"]], "float", 450, 160),
  [fx("wcap", "fade", 400)],
]);
s.addNotes(
`About 40 seconds.
To train the network, one of us wrote each digit 13 to 22 times, which gave 155 recordings.
We trained it on a laptop with a library called snnTorch. Because we had little data, we randomly shifted, stretched and tilted the recordings during training, so the network keeps seeing new versions of the same digits.
The FPGA works with whole numbers, so at the end we rounded every connection weight to an 8-bit whole number.
These pictures are the trained weights. Red connections push a neuron to fire, and blue ones hold it back. In the lower picture, each group of neurons supports its own digit.`);

// =====================================================================================
// 6. Hardware
// =====================================================================================
pres.addSection({ title: "Implementation" });
s = slide("CONTENT_LIGHT", "Implementation", { type: "morph", dur: 1100 });
s.addText("Our FPGA core only does work when a spike arrives.", { placeholder: "title" });
{
  R(s, { x: ML, y: 2.05, w: 7.25, h: 4.65, line: C.accent4, lw: 1, name: "soc" });
  T(s, "Zynq-7020 chip", { x: ML + 0.25, y: 2.18, w: 2.5, h: 0.26, fontSize: 13, color: C.text2, name: "soclab" });
  R(s, { x: ML + 0.25, y: 3.55, w: 2.2, h: 1.6, fill: C.background2, name: "ps" });
  T(s, "Processor", { x: ML + 0.45, y: 3.72, w: 1.85, h: 0.28, fontSize: 15, fontFace: SEMI, name: "psk" });
  T(s, "Sends each recording and reads back the answer.", { x: ML + 0.45, y: 4.08, w: 1.85, h: 0.95, fontSize: 13, color: C.text2, lineSpacingMultiple: 1.05, name: "psv" });
  const CX = 4.15, CY = 2.45, CWd = 3.5, CH = 4.05;
  L(s, ML + 2.45, 4.35, CX, 4.35, { color: C.text2, width: 1.25, arrow: true, name: "arr" });
  R(s, { x: CX, y: CY, w: CWd, h: CH, fill: "FFFFFF", line: C.text1, lw: 1.25, name: "core" });
  T(s, "AirPen core on the FPGA", { x: CX + 0.2, y: CY + 0.15, w: CWd - 0.4, h: 0.28, fontSize: 14, fontFace: SEMI, name: "corek" });
  const stages = [["Spike encoder", "Turns movement into spikes."], ["Hidden layer", "128 neurons update in one clock cycle."], ["Output layer", "10 neurons count the votes."]];
  stages.forEach(([a, b], i) => {
    const y = CY + 0.6 + i * 0.98, hl = i === 1;
    R(s, { x: CX + 0.2, y, w: CWd - 0.4, h: 0.74, fill: hl ? C.accent1 : C.background2, name: hl ? "!!core" : "st" + i });
    T(s, a, { x: CX + 0.35, y: y + 0.1, w: CWd - 0.7, h: 0.26, fontSize: 14, fontFace: SEMI, color: hl ? "FFFFFF" : C.text1, name: "stk" + i });
    T(s, b, { x: CX + 0.35, y: y + 0.4, w: CWd - 0.7, h: 0.26, fontSize: 12, color: hl ? "FFFFFF" : C.text2, name: "stv" + i });
    if (i < 2) L(s, CX + CWd / 2, y + 0.74, CX + CWd / 2, y + 0.98, { color: C.text2, width: 1, arrow: true, name: "sta" + i });
  });
  const TH = { x: CX + 0.2, y: CY + CH - 0.6, w: 1.0, h: 1.0 * geo.weights.h / geo.weights.w };
  V.heat(s, 0, TH);                                  // the trained weights shrink into the chip
  T(s, "Weights stored on the chip.", { x: TH.x + TH.w + 0.15, y: TH.y + TH.h / 2 - 0.12, w: 2.2, h: 0.24, fontSize: 12, color: C.text2, name: "wlab" });
  const RX = 8.55, RW = MR - RX;
  T(s, "FPGA resources used", { x: RX, y: 2.05, w: RW, h: 0.3, fontSize: 16, fontFace: SEMI, name: "resk" });
  const res = [["Logic cells (LUT)", 48], ["Registers (FF)", 20], ["Block RAM", 9], ["Multipliers (DSP)", 0]];
  res.forEach(([a, p], i) => {
    const y = 2.62 + i * 0.78, zero = p === 0;
    T(s, a, { x: RX, y, w: 2.8, h: 0.26, fontSize: 15, color: C.text1, name: "rk" + i });
    T(s, p + "%", { x: MR - 1.0, y, w: 1.0, h: 0.26, fontSize: 15, fontFace: SEMI, color: zero ? C.accent1 : C.text1, align: "right", name: "rp" + i });
    R(s, { x: RX, y: y + 0.38, w: RW, h: 0.08, fill: C.accent4, name: "rt" + i });
    if (!zero) R(s, { x: RX, y: y + 0.38, w: RW * p / 100, h: 0.08, fill: C.text1, name: "rf" + i });
  });
  T(s, "The design needs no multipliers, because the network only adds and compares numbers.", { x: RX, y: 5.85, w: RW, h: 0.62, fontSize: 14, color: C.text2, lineSpacingMultiple: 1.07, name: "resnote" });
}
chrome(s, 6);
builds([
  [fx("resk", "fade", 400)],
  stagger([["rk0", "rp0", "rt0"], ["rk1", "rp1", "rt1"], ["rk2", "rp2", "rt2"], ["rk3", "rp3", "rt3"]], "fade", 400, 150)
    .concat([fx("rf0", "wipeLeft", 700, 150), fx("rf1", "wipeLeft", 700, 300), fx("rf2", "wipeLeft", 700, 450)]),
  [fx("resnote", "float", 500)],
]);
s.addNotes(
`About 45 seconds.
This is our design on the FPGA. The processor sends each recording to our core and reads back the answer.
Inside the core, the spike encoder makes the spikes, and then the hidden layer and the output layer do the work.
The main idea is in the hidden layer. There is one adder for each of the 128 neurons, so when a spike arrives, all 128 neurons update in the same clock cycle. When no spike arrives, there is nothing to add.
The trained weights are stored on the chip itself.
On the right you can see how much of the FPGA we used: about half of the logic, a fifth of the registers, very little memory, and no multipliers at all, because the network only adds and compares numbers.`);

// =====================================================================================
// 7. Results: correctness and speed (dark). The hidden layer zooms up to fill the screen.
// =====================================================================================
pres.addSection({ title: "Results" });
s = slide("CONTENT_DARK", "Results", { type: "morph", dur: 1400 });
fullCore(s);
s.addText("The FPGA matches our software exactly and is hundreds of times faster.", { placeholder: "title" });
{
  T(s, [run("0.36", { fontSize: 120 }), run(" ms", { fontSize: 48 })], { x: ML - 0.06, y: 1.95, w: 6.6, h: 1.85, fontFace: LIGHT, color: C.accent5, charSpacing: -2, valign: "bottom", name: "bigms" });
  T(s, "to recognise one recording on the FPGA.", { x: ML, y: 3.95, w: 6.5, h: 0.32, fontSize: 18, color: C.background1, name: "mslab" });
  L(s, ML, 4.6, 6.45, 4.6, { color: DARK_LINE, width: 1, name: "msrule" });
  T(s, "That is about 500 times faster than the same network running on the board's processor.", { x: ML, y: 4.8, w: 5.8, h: 0.66, fontSize: 16, color: C.accent3, lineSpacingMultiple: 1.1, name: "armcmp" });
  T(s, "Timed on the board using our first FPGA build.", { x: ML, y: 6.35, w: 5.8, h: 0.24, fontSize: 12, color: C.accent6, name: "msnote" });
  const RX = 7.45, RW = MR - RX;
  const stats = [
    ["0", "differences from our Python model across 50 test recordings."],
    ["92%", "of the additions are skipped, because silent inputs need no work."],
    ["2.8 KB", "is all the memory the trained network needs."],
  ];
  stats.forEach(([n, t], i) => {
    const y = 2.15 + i * 1.4;
    if (i > 0) L(s, RX, y - 0.25, MR, y - 0.25, { color: DARK_LINE, width: 1, name: "srule" + i });
    T(s, n, { x: RX, y: y - 0.02, w: 2.0, h: 0.72, fontSize: 42, fontFace: LIGHT, color: C.background1, charSpacing: -1, name: "sn" + i });
    T(s, t, { x: RX + 2.15, y: y + 0.08, w: RW - 2.15, h: 0.75, fontSize: 15, color: C.accent3, lineSpacingMultiple: 1.08, name: "st" + i });
  });
}
chrome(s, 7, true);
builds([
  [fx("bigms", "zoom", 700)],
  [fx("mslab", "fade", 400), fx(["msrule", "armcmp"], "float", 500, 250)],
  stagger([["sn0", "st0"], ["srule1", "sn1", "st1"], ["srule2", "sn2", "st2"]], "float", 500, 220),
  [fx("msnote", "fade", 400)],
]);
s.addNotes(
`About 40 seconds.
Now the results. First, correctness. We ran 50 test recordings on the board and compared every spike with our Python model. There were zero differences.
Second, speed. The FPGA recognises one recording in 0.36 milliseconds. That is about 500 times faster than running the same network on the board's own processor.
Because silent inputs need no work, 92 percent of the additions are skipped. And the whole trained network fits in 2.8 kilobytes, small enough to live on the chip.

If someone asks how the 500 times was worked out: per time step, the FPGA takes 3.6 microseconds and the processor takes about 2 milliseconds.`);

// =====================================================================================
// 8. Results: accuracy. The full screen shrinks back into our network's bar.
// =====================================================================================
s = slide("CONTENT_LIGHT", "Results", { type: "morph", dur: 1200 });
s.addText("The network correctly recognises 76% of digits it has never seen.", { placeholder: "title" });
{
  const rows = [
    ["A regular network given the raw signal", 82, C.text2],
    ["Our spiking network", 76, C.accent1],
    ["A regular network given the same spikes", 76, C.text2],
    ["Random guessing", 10, C.accent4],
  ];
  const BX = 4.55, BW = 2.6;
  rows.forEach(([a, v, col], i) => {
    const y = 2.2 + i * 0.72, ours = i === 1;
    T(s, a, { x: ML, y: y + 0.03, w: 3.75, h: 0.28, fontSize: 15, fontFace: ours ? SEMI : REG, color: ours ? C.accent1 : C.text1, name: "ak" + i });
    R(s, { x: BX, y, w: BW * v / 100, h: 0.34, fill: col, name: ours ? "!!core" : "ab" + i });
    T(s, v + "%", { x: BX + BW * v / 100 + 0.1, y: y + 0.04, w: 0.8, h: 0.28, fontSize: 15, fontFace: SEMI, color: ours ? C.accent1 : C.text1, name: "av" + i });
  });
  T(s, "Every recording was tested by a model that never saw it during training.", { x: ML, y: 5.12, w: 7.0, h: 0.26, fontSize: 13, color: C.text2, name: "method" });
  T(s, "Our spiking network is as accurate as a regular network that sees the same spikes. The gap to 82% comes from turning movement into spikes, so better spike encoding is our next step.", { x: ML, y: 5.6, w: 7.0, h: 0.95, fontSize: 15, color: C.text1, lineSpacingMultiple: 1.08, name: "ains" });
  const CM = [[10,1,0,0,0,0,1,1,1,0],[0,12,0,0,0,1,0,0,0,0],[1,0,16,0,0,0,0,1,0,0],[1,0,2,7,0,5,0,1,0,1],[0,0,0,0,11,1,0,0,1,0],[0,1,1,3,0,10,0,0,0,0],[2,0,0,0,2,0,9,1,0,0],[1,1,3,0,0,0,0,17,0,0],[0,0,0,1,0,0,0,0,12,0],[0,0,0,1,0,0,1,0,0,14]];
  const cs = 0.34, MX = 9.0, MY = 2.6, mx = 17;
  T(s, "Predicted digit", { x: MX, y: MY - 0.56, w: 10 * cs, h: 0.24, fontSize: 13, fontFace: SEMI, color: C.text2, align: "center", name: "cmx" });
  T(s, "Actual digit", { x: MX - 1.32, y: MY + 5 * cs - 0.13, w: 1.6, h: 0.26, fontSize: 13, fontFace: SEMI, color: C.text2, align: "center", rotate: 270, name: "cmy" });
  for (let d = 0; d < 10; d++) {
    T(s, String(d), { x: MX + d * cs, y: MY - 0.27, w: cs, h: 0.22, fontSize: 12, color: C.text2, align: "center", name: "cmc" + d });
    T(s, String(d), { x: MX - 0.3, y: MY + d * cs + (cs - 0.22) / 2, w: 0.22, h: 0.22, fontSize: 12, color: C.text2, align: "center", name: "cmr" + d });
  }
  for (let r = 0; r < 10; r++) for (let c = 0; c < 10; c++) {
    const v = CM[r][c], x = MX + c * cs, y = MY + r * cs;
    R(s, { x, y, w: cs, h: cs, fill: v ? C.accent1 : C.background2, ft: v ? Math.round(100 - 100 * (0.12 + 0.88 * v / mx)) : 0, line: C.background1, lw: 1, name: `cm${r}${c}` });
    if (v) T(s, String(v), { x, y: y + (cs - 0.2) / 2, w: cs, h: 0.2, fontSize: 11, align: "center", color: v / mx > 0.45 ? "FFFFFF" : C.text1, fontFace: r === c ? SEMI : REG, name: `cmt${r}${c}` });
  }
  T(s, "Most mistakes are between 3 and 5, and between 7 and 2.", { x: MX - 0.3, y: MY + 10 * cs + 0.18, w: 10 * cs + 0.3, h: 0.5, fontSize: 12, color: C.text2, lineSpacingMultiple: 1.05, name: "cmcap" });
}
chrome(s, 8);
builds([
  [fx(["ak1", "av1"], "fade", 400)],
  [fx("ab0", "wipeLeft", 600), fx(["ak0", "av0"], "fade", 400, 100), fx("ab2", "wipeLeft", 600, 200), fx(["ak2", "av2"], "fade", 400, 300), fx("ab3", "wipeLeft", 500, 400), fx(["ak3", "av3"], "fade", 400, 450)],
  [fx("method", "fade", 400)],
  [fx("ains", "float", 500)],
]);
s.addNotes(
`About 45 seconds.
How accurate is it? We tested every recording with a model that had not seen it during training. Our spiking network gets 76 percent right. Random guessing would get 10 percent.
For comparison we also trained regular neural networks. One that gets the same spikes also scores 76 percent, so our spiking network is just as good, while using far fewer connections and no multiplications.
One that gets the raw sensor signal scores 82 percent, so we lose a little when we turn movement into spikes.
On the right are the common mistakes: 3 and 5, and 7 and 2, which are written with similar strokes. With only 155 recordings from one person, more data is the obvious next step.`);

// =====================================================================================
// 9. Demo (dark). Our network's bar zooms up to fill the screen.
// =====================================================================================
pres.addSection({ title: "Demo and close" });
s = slide("CONTENT_DARK", "Demo and close", { type: "morph", dur: 1400 });
fullCore(s);
s.addText("We will now show AirPen working live.", { placeholder: "title" });
{
  R(s, { x: DASH.x - 0.02, y: DASH.y - 0.02, w: DASH.w + 0.04, h: DASH.h + 0.04, line: DARK_LINE, lw: 1, name: "shotframe" });
  V.dash(s);
  T(s, "The dashboard after a recorded 7, replayed on the laptop.", { x: DASH.x, y: DASH.y + DASH.h + 0.1, w: DASH.w, h: 0.24, fontSize: 12, color: C.accent6, name: "shotcap" });
  const RX = 8.85, RW = MR - RX;
  T(s, "In the demo", { x: RX, y: 2.05, w: RW, h: 0.3, fontSize: 17, fontFace: SEMI, color: C.background1, name: "demok" });
  const steps = [["Write", "A digit is written in the air, and recording starts when the pen moves."], ["Watch", "Spikes travel through the network to the ten output neurons."], ["Replay", "Saved recordings run through the FPGA core."]];
  steps.forEach(([a, b], i) => {
    const y = 2.52 + i * 0.8;
    T(s, a, { x: RX, y, w: 1.0, h: 0.26, fontSize: 15, fontFace: SEMI, color: C.accent5, name: "dk" + i });
    T(s, b, { x: RX + 1.02, y, w: RW - 1.02, h: 0.62, fontSize: 14, color: C.accent3, lineSpacingMultiple: 1.05, name: "dv" + i });
  });
  const BY = DASH.y + DASH.h - 1.62;
  R(s, { x: RX, y: BY, w: RW, h: 1.62, fill: DARK_SURFACE, name: "todaybox" });
  T(s, "How it runs today", { x: RX + 0.22, y: BY + 0.15, w: RW - 0.44, h: 0.26, fontSize: 14, fontFace: SEMI, color: C.background1, name: "todayk" });
  T(s, "For live writing, the board's processor reads the sensor and runs the same network. The FPGA core runs on saved recordings and gives the same answers.", { x: RX + 0.22, y: BY + 0.47, w: RW - 0.44, h: 1.05, fontSize: 13, color: C.accent3, lineSpacingMultiple: 1.07, name: "todayv" });
}
chrome(s, 9, true);
builds([
  [fx(["shotframe", "!!dash"], "zoom", 700)],
  [fx("shotcap", "fade", 400), fx("demok", "fade", 400, 100)],
  stagger([["dk0", "dv0"], ["dk1", "dv1"], ["dk2", "dv2"]], "float", 450, 180),
  [fx(["todaybox", "todayk", "todayv"], "float", 500)],
]);
s.addNotes(
`About 20 seconds here, then about 60 seconds of live demo.
Before the demo, one honest note. Our own FPGA design could not read the sensor in time. So for live writing, the board's processor reads the sensor and runs the same network, which gives exactly the same answers as the FPGA. To show the FPGA itself, we replay saved recordings through it.

Demo plan:
Live pen (bridge started with --mode base): write two or three digits. Point out the movement, the spikes moving through the network and the vote bars.
FPGA (bridge started with --no-sensor): press R to replay saved recordings. The engine label then reads FPGA.
Switching between the two restarts the program on the board, so start the mode you want to show before the talk. If the sensor freezes, use Replay.`);

// =====================================================================================
// 10. Summary (dark)
// =====================================================================================
s = slide("CONTENT_DARK", "Demo and close", { type: "morph", dur: 1000 });
fullCore(s);
s.addText("In summary, we built a working air-writing system on an FPGA.", { placeholder: "title" });
V.dash(s, -OFF);
{
  const cols = [
    ["What we achieved", [
      "The system works from the sensor pen to the live dashboard.",
      "Our FPGA core gives the same answers as our software model.",
      "It recognises a digit in 0.36 ms without any multipliers.",
      "It is correct on 76% of digits it has never seen.",
    ]],
    ["What we would do next", [
      "Record more digits from more people.",
      "Improve how movement is turned into spikes.",
      "Read the sensor directly through our own FPGA design.",
      "Extend the system from digits to letters.",
    ]],
  ];
  cols.forEach(([h, items], ci) => {
    const x = ML + ci * 6.2, w = 5.6;
    T(s, h, { x, y: 1.85, w, h: 0.34, fontSize: 18, fontFace: SEMI, color: ci === 0 ? C.accent5 : C.background1, name: "ch" + ci });
    items.forEach((t, i) => {
      const y = 2.42 + i * 0.72;
      L(s, x, y - 0.12, x + w, y - 0.12, { color: DARK_LINE, width: 1, name: `cr${ci}${i}` });
      T(s, t, { x, y, w, h: 0.5, fontSize: 16, color: ci === 0 ? C.background1 : C.accent3, lineSpacingMultiple: 1.05, name: `ci${ci}${i}` });
    });
  });
  T(s, "Thank you. We are happy to take your questions.", { x: ML, y: 5.75, w: 11.5, h: 0.8, fontSize: 36, fontFace: LIGHT, color: C.background1, valign: "bottom", name: "thanks" });
}
chrome(s, 10, true);
builds([
  [fx("ch0", "fade", 400)],
  stagger([["cr00", "ci00"], ["cr01", "ci01"], ["cr02", "ci02"], ["cr03", "ci03"]], "float", 450, 150),
  [fx("ch1", "fade", 400)],
  stagger([["cr10", "ci10"], ["cr11", "ci11"], ["cr12", "ci12"], ["cr13", "ci13"]], "float", 450, 150),
  [fx("thanks", "zoom", 700)],
]);
s.addNotes(
`About 30 seconds.
To sum up, we built a complete system, from the pen to the dashboard. Our FPGA core gives the same answers as our software, recognises a digit in about a third of a millisecond and needs no multipliers. It gets 76 percent of unseen digits right.
Next, we would collect more data from more people, improve the spike encoding, read the sensor directly in our FPGA design and try letters.
Thank you. We are happy to answer your questions.

Short answers for likely questions:
Why only 76 percent? We had 155 recordings from one person. A regular network given the same spikes also gets 76 percent, so the limit is the data and the spike encoding, and the spiking network itself costs nothing.
Why use a spiking network? Most of the input is silence, so the FPGA skips 92 percent of the work and needs no multipliers.
Why does the live demo use the processor? Our FPGA design could not detect the sensor in time. The processor runs the same network and gives the same answers.
What clock speed? Our first build ran at 100 MHz. It worked, but it was slightly too fast for the chip's timing rules, so we rebuilt it at 50 MHz. That roughly doubles the time, which is still hundreds of times faster than the processor.
How big is the network? 12 inputs, 128 hidden neurons and 10 outputs: 2,816 weights of 8 bits each.
How many resources? About 25,600 logic cells (LUTs), 48 percent of the chip, and no DSP multipliers.`);

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  fs.writeFileSync(PLAN_OUT, JSON.stringify(PLAN, null, 1));
  console.log("wrote", OUT, "and", PLAN_OUT);
})();
