"use strict";
// Show me how: the button, the offer the first time, and in the practice (/practice/) the strip along the bottom that says
// what to do next. The page above it is the real one, on pretend cameras; each step watches for what it asked to happen.

const DARK_CAM = "practice2", LOST_CAM = "practice3", DARK_ISO = "100";      // as in practice.py
const camOf = (id) => state.cameras.find((c) => c.id === id);
const isoOf = (id) => camOf(id)?.state.settings.iso;
const allRoll = () => state.cameras.length > 0 && state.cameras.every((c) => c.state.recording);
const noneRolls = () => !state.cameras.some((c) => c.state.recording || unsureRec(c));
const showMe = { step: 0, since: 0, gone: false, done: false, filming: false, pad: false, drawn: "" };

// title, say(), want: what to press, done(): whether it has happened
const STEPS = [
  { title: "Open a camera", want: `.tile[data-id="${DARK_CAM}"] [data-key="more"]`,
    say: () => `Presenter is too dark. ${press("⋯")} under its picture to open its settings.`,
    done: () => state.focusId === DARK_CAM || isoOf(DARK_CAM) !== DARK_ISO },
  { title: "Make it brighter", want: "#exposureSettings [data-setting=\"iso\"], #picker [data-value=\"800\"]",
    say: () => (state.focusId === DARK_CAM ? `${press("ISO")}, then pick 800. A higher number is brighter.` : `${press("⋯")} under Presenter, then ISO.`),
    done: () => isoOf(DARK_CAM) !== DARK_ISO },
  { title: "Back to every camera", want: "#backBtn", say: () => `That's better. ${showMe.pad ? "Press B until you" : `${press("Done")} to`} see them all again.`,
    done: () => !state.focusId },
  { title: "Record", want: "#recAllBtn, #recFloat", say: () => `${press("Record all")}. Every camera starts together.`, done: allRoll },
  { title: "If a camera drops out", start: () => { showMe.gone = false; api("POST", "/api/practice/lose").catch(() => {}); },
    say: () => (camOf(LOST_CAM)?.state.connected ? "Watch Guest."
      : "Guest has lost its connection. REC? means it may well still be filming, so leave it. Multicam finds it again by itself."),
    done: () => { const on = camOf(LOST_CAM)?.state.connected; if (!on) showMe.gone = true; return showMe.gone && on; } },
  { title: "Stop", want: "#recAllBtn, #recFloat", say: () => `Guest is back. ${press("Stop all")}, and check that no picture still says it is recording.`,
    done: noneRolls },
];

function press(what) {
  return `${showMe.pad ? "Go to" : matchMedia("(pointer: coarse)").matches ? "Tap" : "Click"} ${what}${showMe.pad ? " and press A" : ""}`;
}
const goTo = (path) => { location.href = path + location.search; };

function openPractice() {
  if (state.cameras.some((c) => c.state.recording || unsureRec(c)) || (PROMPTER_FILMS && (shoot.recording || shoot.starting))) {
    toast("The cameras are recording. Practise when they have stopped", "warning");
    return;
  }
  goTo("/practice/");
}

// The large card: the offer the first time, and the end of the practice
function showCard(title, lines, buttons) {
  closeQuick(); closeFocusBar();
  $("#showMe").replaceChildren(el("div", { class: "sheet" }, el("h2", {}, title), ...lines,
    el("div", { class: "show-me-buttons" }, buttons.map(([label, does, main]) =>
      el("button", { class: `btn big${main ? " primary" : ""}`, onclick: () => { hideCard(); does(); } }, label)))));
  $("#showMe").classList.remove("hidden");
  $("#showMe .primary").focus({ preventScroll: true });
}
const hideCard = () => $("#showMe").classList.add("hidden");
const cardShown = () => !$("#showMe").classList.contains("hidden");

function offerPractice() {
  const seen = () => api("POST", "/api/show_me", {}).catch(() => {});      // asked once, not at every start
  showCard("Welcome to Multicam", [el("p", {}, "Try it on four pretend cameras first. It takes about 2 minutes, and nothing real is recorded or changed."),
    el("p", { class: "hint" }, "You can come back to it any time: Show me how, at the top.")],
  [["Show me how", () => seen().then(openPractice), true], ["Add my cameras", () => { seen(); openManager(); }], ["Skip", seen]]);
}

function endPractice() {
  showMe.done = true;
  showCard("That's all there is to it", [el("dl", { class: "show-me-list" },
    [["Record all", "Starts and stops every camera together"], ["⋯", "Everything about one camera"], ["REC?", "Out of reach, and maybe still filming"],
      ["ISO, shutter, F-number", "Under each picture, to change without opening it"], ["Live", "Pick the camera on air as you record"]]
      .flatMap(([name, means]) => [el("dt", {}, name), el("dd", {}, means)]))],
  [["Leave practice", () => goTo("/"), true], ["Go through it again", practiseAgain], ["Look around", renderCoach]]);
}
async function practiseAgain() {
  if (state.focusId) closeFocus();
  try { await api("POST", "/api/practice/again"); } catch (e) { toast(e.message, "error"); }
  Object.assign(showMe, { step: 0, done: false });
  renderCoach();
}
function nextStep() {
  showMe.step++;
  showMe.since = Date.now();
  if (showMe.step >= STEPS.length) endPractice(); else STEPS[showMe.step].start?.();
  renderCoach();
}

function renderCoach() {
  if (!showMe.pad && aim.pad) showMe.pad = true;
  const step = showMe.done ? null : STEPS[showMe.step];
  const want = step?.want && !cardShown() ? [...document.querySelectorAll(step.want)] : [];
  for (const node of document.querySelectorAll(".sm-want")) if (!want.includes(node)) node.classList.remove("sm-want");
  for (const node of want) node.classList.add("sm-want");
  const title = step ? step.title : "Look around", say = step ? step.say() : "Try anything you like. These cameras are pretend.";
  const now = [showMe.step, title, say, showMe.filming, showMe.done].join("|");
  if (now === showMe.drawn) return;
  showMe.drawn = now;
  $("#coach").classList.toggle("filming", showMe.filming);
  setText($("#coachPill"), showMe.filming ? "The real cameras are recording" : "Practice. Nothing is recorded");
  setText($("#coachCount"), step ? `${showMe.step + 1} of ${STEPS.length}` : "");
  setText($("#coachTitle"), title);
  setText($("#coachSay"), say);
  $("#coachSkip").classList.toggle("hidden", !step);
}
// Everything on the page stays above the strip, however many lines it has
function fitCoach() { document.documentElement.style.setProperty("--coach", `${$("#coach").offsetHeight}px`); }

function tickCoach() {
  const step = STEPS[showMe.step];
  if (state.cameras.length && step && !showMe.done && !cardShown() && Date.now() - showMe.since > 700 && step.done()) nextStep();
  else renderCoach();
}
// The practice hides the real cameras, so it says when those start recording
async function watchReal() {
  try { showMe.filming = ((await (await fetch("/api/ping")).json()).busy || []).includes("recording"); } catch { /* asked again soon */ }
}

function initShowMe() {
  $("#showMeBtn").onclick = openPractice;
  $("#showMeBtn").classList.toggle("hidden", PRACTICE);
  document.addEventListener("keydown", (e) => {      // before the page's own Escape: the card is on top
    if (e.key !== "Escape" || !cardShown() || answer) return;
    e.stopImmediatePropagation();
    if (PRACTICE) { hideCard(); renderCoach(); } else [...document.querySelectorAll("#showMe button")].pop().click();
  }, true);
  if (!PRACTICE) {
    if (!IN_FRAME) api("GET", "/api/show_me").then((d) => { if (d.offer) offerPractice(); }).catch(() => {});
    return;
  }
  document.documentElement.classList.add("practice");
  $("#camerasBtn").classList.add("hidden");      // adding real cameras is no part of it
  $("#coach").classList.remove("hidden");
  $("#coachSkip").onclick = nextStep;
  $("#coachLeave").onclick = () => goTo("/");
  new ResizeObserver(fitCoach).observe($("#coach"));
  setInterval(tickCoach, 250);
  watchReal();
  setInterval(watchReal, 4000);
}
