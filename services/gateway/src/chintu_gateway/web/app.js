import { FINISHED, COLUMNS, agentName, profileName, pairingSecret, eventReader, liveReply, liveWords, column, validDay, missing, profiles, blocks } from "./core.js";

// The token stays in this browser's storage for this address. The page's policy allows no script and no connection but
// the gateway's own, and everything the gateway sends is placed as text, never as HTML.
const store = { get: k => localStorage.getItem("chintu." + k), set: (k, v) => v == null ? localStorage.removeItem("chintu." + k) : localStorage.setItem("chintu." + k, v) };
const root = document.getElementById("app");
const state = { projects: [], providers: [], chats: [], board: false, ataria: false, pending: 0 };
let place = "", leave = null;   // what the right side shows, and how to stop it

// --- Small helpers ---
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter(c => c != null && c !== false));
  return node;
}
const button = (text, onclick, cls = "") => el("button", { type: "button", className: cls, onclick }, text);
const field = (title, input) => el("label", {}, el("span", {}, title), input);
const id = () => crypto.randomUUID();
const wait = ms => new Promise(done => setTimeout(done, ms));
function ago(stamp) {
  const s = (Date.now() - new Date(stamp)) / 1000, f = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  return s < 60 ? "just now" : s < 3600 ? f.format(-Math.floor(s / 60), "minute") : s < 86400 ? f.format(-Math.floor(s / 3600), "hour") : f.format(-Math.floor(s / 86400), "day");
}
let toastTimer;
function say(text) {
  document.querySelector(".toast")?.remove();
  document.body.append(el("div", { className: "toast", role: "alert", onclick: e => e.currentTarget.remove() }, text));
  clearTimeout(toastTimer); toastTimer = setTimeout(() => document.querySelector(".toast")?.remove(), 7000);
}
const fail = error => { if (error.name !== "AbortError") say(error.message); };
/** Runs a button's work once at a time and shows what went wrong. */
const act = work => async e => { const b = e?.currentTarget; if (b) b.disabled = true; try { await work(); } catch (error) { fail(error); } finally { if (b) b.disabled = false; } };

class ApiError extends Error { constructor(status, code, message, details) { super(message); Object.assign(this, { status, code, details }); } }
async function call(method, path, body, signal) {
  let answer;
  const slow = AbortSignal.timeout(20000);
  try {
    answer = await fetch("/api/v1" + path, { method, cache: "no-store", redirect: "error", credentials: "omit", signal: signal ? AbortSignal.any([signal, slow]) : slow,
      headers: { "X-Chintu-Protocol": "1", Accept: "application/json", ...(store.get("token") && { Authorization: "Bearer " + store.get("token") }), ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body) });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, "unreachable", "Can't reach the computer. Check that Tailscale is on here and the computer is awake.");
  }
  if (answer.status === 204) return null;
  const value = await answer.json().catch(() => ({}));
  if (answer.ok) return value;
  if (answer.status === 401 && store.get("token")) { store.set("token", null); start("This device is no longer paired. Pair it again."); }
  throw new ApiError(answer.status, value.error?.code || "http_" + answer.status, value.error?.message || "The computer answered " + answer.status + ".", value.error?.details);
}
const get = (path, signal) => call("GET", path, null, signal), post = (path, body) => call("POST", path, body);
const q = values => "?" + new URLSearchParams(values);

// --- Pairing ---
function start(note) {
  leave?.(); leave = null;
  const linked = pairingSecret(location.hash);
  if (location.hash) history.replaceState(null, "", location.pathname);   // the one-time code does not stay in the address
  if (store.get("token") && !linked) return home();
  const installed = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
  const code = el("input", { autocapitalize: "off", autocomplete: "off", spellcheck: false, placeholder: "Pairing code" });
  const pair = text => act(async () => {
    const secret = pairingSecret(text ?? code.value);
    if (!secret) return say("That is not a Chintu pairing code.");
    const kind = /iPad|Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1 ? "iPad" : /iPhone/.test(navigator.userAgent) ? "iPhone" : "Browser";
    const answer = await post("/pair", { enrollment_secret: secret, client_name: kind + " web app", ...(store.get("token") && { previous_token: store.get("token") }) });
    store.set("token", answer.token); store.set("client", answer.client_id);
    home();
  });
  const paste = act(async () => { code.value = await navigator.clipboard.readText(); await pair()(); });
  root.className = "";
  root.replaceChildren(el("main", { className: "welcome" }, el("h1", {}, "Chintu"), note && el("p", { className: "warn" }, note),
    linked && !installed ? [
      el("p", {}, "Put Chintu on your Home Screen first. The Home Screen app keeps its own pairing."),
      el("ol", {}, el("li", {}, "Tap Copy the code."), el("li", {}, "Tap Share, then Add to Home Screen."), el("li", {}, "Open Chintu there and tap Paste the code.")),
      el("div", { className: "buttons" },
        button("Copy the code", act(async () => { await navigator.clipboard.writeText(linked); say("Copied. It works once, for ten minutes."); }), "main"),
        button("Use it in this browser", pair(linked)))]
    : [
      el("p", {}, "On the computer, open Chintu, choose Show pairing QR, then iPhone, iPad or browser. Scan that code with this device's camera."),
      navigator.clipboard?.readText && el("div", { className: "buttons" }, button("Paste the code", paste, "main")),
      field("Or type it", code), button("Pair", pair())]));
}

// --- The list on the left ---
const side = el("nav", { className: "pane side", "aria-label": "Chats" }), detail = el("main", { className: "pane detail" });

function home() { root.className = "two"; root.replaceChildren(side, detail); place = ""; empty(); drawSide(); refresh().catch(fail); }
function empty() { detail.replaceChildren(el("div", { className: "scroll dim" }, "Choose a chat.")); }

async function refresh() {
  const [info, projects, agents, chats] = await Promise.all([get("/info"), get("/projects"), get("/capabilities"), get("/conversations?limit=50")]);
  state.live = !!info.features?.includes("live");
  state.board = !!info.features?.includes("board");
  state.projects = projects.projects; state.providers = agents.providers.filter(p => p.available && p.continuation);   // the others only join squads
  state.chats = chats.conversations.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  drawSide();
  const [decisions, ataria] = await Promise.all([state.board ? get("/decisions?limit=1") : { pending: 0 }, get("/ataria").catch(() => ({}))]);
  state.pending = decisions.pending; state.ataria = !!ataria.enabled;
  drawSide();
}

function drawSide() {
  const row = (key, title, small, open, count) => el("button", { type: "button", className: "row", "aria-current": String(place === key), onclick: open }, count ? el("span", { className: "count" }, String(count)) : null, el("b", {}, title), small && el("small", {}, small));
  const at = side.querySelector(".scroll")?.scrollTop || 0;
  const scroll = el("div", { className: "scroll" },
    state.board && [row("board", "Cards", null, board, state.pending), row("agents", "Agents", null, agents)],
    row("notes", "Notes", null, notes),
    state.ataria && row("ataria", "Ataria", null, act(async () => { const link = await post("/ataria/link"); location.href = link.path; })),
    el("h2", {}, "Chats"),
    state.chats.map(c => row(c.conversation_id, c.title || "New chat", [agentName(c.provider), profileName(c.execution_profile), ago(c.updated_at)].join(" · "), () => chat(c))),
    !state.chats.length && el("p", { className: "dim" }, "No chats yet."));
  side.replaceChildren(el("header", { className: "top" }, el("h1", {}, location.hostname.split(".")[0]), button("Settings", settings, "plain"), button("New chat", newChat, "main")), scroll);
  scroll.scrollTop = at;
}

/** Shows a page on the right (the whole screen on a phone) and returns its scrolling part. */
function show(key, title, ...actions) {
  leave?.(); leave = null; place = key;
  const inner = el("div", { className: "inner" }), scroll = el("div", { className: "scroll" }, inner);
  detail.replaceChildren(el("header", { className: "top" }, el("button", { type: "button", className: "plain back", "aria-label": "Back", onclick: back }, "‹"), el("h1", {}, title), ...actions), scroll);
  if (!root.classList.contains("open")) { root.classList.add("open"); history.pushState({ open: true }, ""); }
  drawSide();
  return inner;
}
const back = () => history.state?.open ? history.back() : closed();
function closed() { leave?.(); leave = null; place = ""; root.classList.remove("open"); if (store.get("token")) { empty(); drawSide(); refresh().catch(fail); } }
addEventListener("popstate", closed);

function settings() {
  const page = show("settings", "Settings");
  const speak = el("input", { type: "checkbox", checked: store.get("speak") !== "off", onchange: e => store.set("speak", e.target.checked ? null : "off") });
  page.append(el("p", {}, "Connected to " + location.hostname + ". Each computer has its own Chintu page: open the other one's to use it."),
    el("label", { className: "check" }, speak, el("span", {}, "Read answers aloud after I speak")),
    button("Forget this computer", act(async () => {
      if (!confirm("Forget this computer? You need a new code to connect again. Chats stay on the computer.")) return;
      await call("DELETE", "/clients/me"); store.set("token", null); start();
    })));
}

// --- Chats ---
function newChat() {
  const page = show("new", "New chat");
  if (!state.projects.length || !state.providers.length) return page.append(el("p", { className: "dim" }, "No workspace or agent is available on this computer."));
  const pick = (items, name) => el("select", {}, items.map(i => el("option", { value: i[name] }, i.display_name || agentName(i[name]))));
  const project = pick(state.projects, "project_id"), agent = pick(state.providers, "provider"), may = el("select"), model = el("select"), note = el("p", { className: "warn" }), saved = el("div");
  const modelField = field("Model", model), go = button("Start", act(() => begin()), "main");
  const chosen = () => [state.projects.find(p => p.project_id === project.value), state.providers.find(p => p.provider === agent.value)];
  const begin = async (from) => {
    const made = await post("/conversations", { conversation_id: id(), project_id: project.value, provider: from?.provider || agent.value, execution_profile: may.value,
      ...(model.value && !from && { model: model.value }), ...(from && { from_session: { provider: from.provider, session_id: from.session_id }, title: from.title.slice(0, 120) }) });
    await refresh(); chat(made.conversation);
  };
  const warn = () => note.textContent = { desktop: "Full access: the agent can do anything on this computer that you can.", screen: "The agent sees this computer's screen and uses its mouse and keyboard. Risky steps wait for you here." }[may.value] || "";
  const settle = () => {
    const [p, a] = chosen(), offered = profiles(p, a), before = may.value;
    may.replaceChildren(...offered.map(x => el("option", { value: x }, profileName(x))));
    may.value = offered.includes(before) ? before : offered[0] || "";
    model.replaceChildren(el("option", { value: "" }, "Default"), ...(a.models || []).map(m => el("option", {}, m)));
    modelField.hidden = (a.models || []).length < 2; go.disabled = !offered.length; warn();
  };
  agent.value = (state.providers.find(p => p.provider !== "scripted") || state.providers[0]).provider;
  project.onchange = agent.onchange = settle; may.onchange = warn; settle();
  page.append(field("Workspace", project), field("Agent", agent), modelField, field("May", may), note, go, el("h2", {}, "Or continue a saved session"),
    button("Show saved sessions", act(async () => {
      const [p] = chosen(), found = await get("/sessions" + q({ project_id: p.project_id }));
      saved.replaceChildren(...found.sessions.map(s => el("button", { type: "button", className: "row", disabled: !s.available, onclick: act(() => begin(s)) },
        el("b", {}, s.title), el("small", {}, [agentName(s.provider), ago(s.updated_at), s.available ? null : s.reason].filter(Boolean).join(" · ")))));
      if (!found.sessions.length) saved.replaceChildren(el("p", { className: "dim" }, "None in this workspace."));
    })), saved);
}

const rendered = text => el("div", { className: "reply" }, blocks(text).map(b => b.code != null ? el("pre", {}, b.code) :
  el("p", {}, b.spans.map(s => s.code != null ? el("code", {}, s.code) : s.bold != null ? el("strong", {}, s.bold) : s.text))));

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
function chat(c) {
  const page = show(c.conversation_id, c.title || "New chat"), gone = new AbortController(), scroll = page.parentNode;
  let running = null, live = liveReply(), unsent = null, hearing = null, talking = null, aloud = false, sending = false;
  const past = el("div"), now = el("div", { "aria-live": "polite" });
  const box = el("textarea", { rows: 1, placeholder: "Message", "aria-label": "Message", oninput: () => { box.style.height = "auto"; box.style.height = box.scrollHeight + "px"; buttons(); },
    onkeydown: e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(hover: hover)").matches) { e.preventDefault(); send(); } } });
  const tools = el("div", { className: "buttons", style: "margin:0" });
  page.append(past, now); detail.append(el("footer", { className: "bar" }, box, tools));
  leave = () => { talking?.done(); gone.abort(); hearing?.abort(); window.speechSynthesis?.cancel(); };
  const down = () => { scroll.scrollTop = scroll.scrollHeight; };
  const near = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 160;

  function buttons() {
    const words = box.value.trim();
    if (talking) return tools.replaceChildren(button("Done", () => talking.done(), "main"), button("Stop", act(async () => { const task = running; talking.done(); if (task) await post("/tasks/" + task.task_id + "/cancel", { message_id: id() }); })));
    tools.replaceChildren(...[
      !running && !words && !hearing && Recognition && state.live && c.execution_profile === "screen" && button("Live", () => talk()),
      running && button("Stop", act(() => post("/tasks/" + running.task_id + "/cancel", { message_id: id() }))),
      !running && !words && Recognition && button(hearing ? "Listening…" : "Talk", hearing ? () => hearing.stop() : listen, "main"),
      !running && (words || !Recognition) && el("button", { type: "button", className: "main", disabled: !words || sending, onclick: () => send() }, "Send")].filter(Boolean));
  }
  function turn(t) {
    const text = t.result?.summary || "";
    return [el("div", { className: "said" }, t.instruction), t.state !== "succeeded" && el("p", { className: "warn" }, { failed: "This turn failed.", cancelled: "Stopped.", interrupted: "Interrupted." }[t.state]), rendered(text),
      window.speechSynthesis && text && button("Read aloud", () => speak(t.result.speech_text || text), "plain")];
  }
  function draw() {
    if (!running) return now.replaceChildren();
    const ask = running.pending_input;
    const follow = near();
    now.replaceChildren(el("div", { className: "said" }, running.instruction), rendered(live.text()),
      ask?.kind === "approval" ? approval(running, ask) : el("p", { className: "dim" }, ask?.question || { queued: "Waiting for its turn…", cancelling: "Stopping…" }[running.state] || live.step || "Working…"));
    if (follow) down();
  }
  /** One action, exactly as shown; anything else needs a new answer. */
  function approval(task, ask) {
    const answer = decision => act(async () => {
      await post("/tasks/" + task.task_id + "/approvals/" + ask.request_id + "/decision", { message_id: id(), expected_task_version: task.task_version, attempt_id: ask.attempt_id, action_digest: ask.action_digest, decision, unlocked: unlocked() });
      running.pending_input = null; draw();
    });
    return el("div", { className: "box" }, el("strong", {}, "Allow this?"), el("p", { className: "pre" }, ask.question), el("div", { className: "buttons" }, button("Allow once", answer("allow"), "main"), button("Don't allow", answer("deny"))));
  }
  async function load() {
    let found = [], cursor = null;
    do { const p = await get("/conversations/" + c.conversation_id + "/tasks" + q({ limit: 100, ...(cursor && { cursor }) }), gone.signal); found.push(...p.tasks); cursor = p.next_cursor; } while (cursor && found.length < 1000);
    found.sort((a, b) => a.created_at.localeCompare(b.created_at));
    const done = found.filter(t => FINISHED.includes(t.state));
    past.replaceChildren(...done.flatMap(turn).filter(Boolean));
    if (!found.length) past.append(el("p", { className: "dim" }, "Say or type what you need."));
    running = found.findLast(t => !FINISHED.includes(t.state)) || null; live = liveReply();
    buttons(); draw(); down();
    if (running) follow();
  }
  async function stream(task) {
    const answer = await fetch("/api/v1/events/stream" + q({ after: live.last, task_id: task.task_id }), { cache: "no-store", credentials: "omit", signal: gone.signal,
      headers: { "X-Chintu-Protocol": "1", Authorization: "Bearer " + store.get("token"), Accept: "text/event-stream" } });
    if (!answer.ok) throw new Error("stream");
    const reader = answer.body.getReader(), text = new TextDecoder(), read = eventReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      const events = read(text.decode(value, { stream: true }));
      events.forEach(live.add);
      if (events.some(e => /^(approval|input)_/.test(e.kind))) running = await get("/tasks/" + task.task_id, gone.signal);
      if (events.length) draw();
      if (live.ended) return void reader.cancel();
    }
  }
  /** Follows the running turn to its end, through lost connections. */
  async function follow() {
    const task = running;
    for (let failures = 0; !gone.signal.aborted && running?.task_id === task.task_id;) {
      try { await stream(task); failures = 0; } catch { failures++; }
      if (gone.signal.aborted) return;
      try {
        const latest = await get("/tasks/" + task.task_id, gone.signal);
        if (FINISHED.includes(latest.state)) {
          running = null; past.append(...turn(latest).filter(Boolean)); draw(); buttons(); down();
          refresh().catch(() => {});
          if (aloud && store.get("speak") !== "off") speak(latest.result?.speech_text || latest.result?.summary || "");
          aloud = false; return;
        }
        running = latest; draw();
      } catch (error) { if (error.status) return fail(error); failures++; }
      await wait(Math.min(1000 * (1 + failures), 10000));
    }
  }
  async function send(restart, again) {
    const words = again ?? box.value.trim();
    if (!words || running || sending) return;
    sending = true; buttons();
    // The same key on a second try after a lost answer, so nothing runs twice.
    if (unsent?.words !== words || unsent?.restart !== restart) unsent = { words, restart, key: id() };
    try {
      const answer = await post("/tasks", { submission_key: unsent.key, project_id: c.project_id, provider: c.provider, instruction: words, execution_profile: c.execution_profile, conversation_id: c.conversation_id, ...(restart && { restart }) });
      unsent = null; if (!again) { box.value = ""; box.style.height = "auto"; }
      past.querySelector(":scope > p.dim:only-child")?.remove();
      live = liveReply(); running = answer.task; draw(); down(); follow();
    } catch (error) {
      if (error.code !== "session_unavailable") fail(error);
      else {
        if (!again) box.value = "";
        const ask = el("div", { className: "box" }, el("p", {}, "This chat's saved session can't be continued. " + error.message),
          el("div", { className: "buttons" }, button("Start again with a recap", () => { ask.remove(); send("recap", words); }, "main"), button("Start fresh", () => { ask.remove(); send("fresh", words); })));
        past.append(ask); down();
      }
    } finally { sending = false; buttons(); }
  }
  /** Live: this device turns speech into text and sends the words as they grow; the computer acts on each part. */
  async function talk() {
    if (running || sending || talking) return;
    window.speechSynthesis?.cancel(); sending = true; buttons();
    let task;
    try {
      task = (await post("/tasks", { submission_key: id(), project_id: c.project_id, provider: c.provider, instruction: "Live", execution_profile: c.execution_profile, conversation_id: c.conversation_id, live: true })).task;
    } catch (error) { return fail(error); } finally { sending = false; buttons(); }
    const line = el("p", { className: "box" }, "● Live. Say what to do and keep talking. Say “stop” to halt.");
    const stop = note => { if (!talking) return; talking = null; ear.onend = null; ear.abort(); line.remove(); buttons(); if (note) say(note); };
    const words = liveWords(message => post("/tasks/" + task.task_id + "/words", message), () => stop("Live ended."));
    const ear = new Recognition(); ear.lang = navigator.language; ear.interimResults = ear.continuous = true;
    let done = 0;
    ear.onresult = e => {
      while (done < e.results.length && e.results[done].isFinal) { const text = e.results[done++][0].transcript; line.textContent = "● " + text; words.heard(text, true); }
      const now = [...e.results].slice(done).map(r => r[0].transcript).join("");
      if (now.trim()) { line.textContent = "● " + now; words.heard(now, false); }
    };
    ear.onerror = e => { if (e.error !== "no-speech" && e.error !== "aborted" && e.error !== "network") { words.end(); stop("This device won't let a web app listen here (" + e.error + ")."); } };
    ear.onend = () => { done = 0; setTimeout(() => { if (talking) try { ear.start(); } catch { /* it is still running */ } }, 200); };   // browsers end a session after a while
    talking = { done: () => { words.end(); stop(); } };
    past.querySelector(":scope > p.dim:only-child")?.remove();
    detail.querySelector("footer.bar").before(line);
    live = liveReply(); running = task; draw(); down(); buttons(); follow().finally(() => stop());
    try { ear.start(); } catch { words.end(); stop("Speech recognition did not start."); }
  }
  function speak(text) { speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text)); }
  function listen() {
    window.speechSynthesis?.cancel();
    if (store.get("speak") !== "off" && window.speechSynthesis) speechSynthesis.speak(new SpeechSynthesisUtterance(""));   // iOS lets a page speak later only after a tap
    const one = hearing = new Recognition();
    one.lang = navigator.language; one.interimResults = true;
    let words = "";
    one.onresult = e => { words = [...e.results].map(r => r[0].transcript).join(""); now.replaceChildren(el("p", { className: "dim" }, words)); down(); };
    one.onerror = e => { if (e.error !== "no-speech" && e.error !== "aborted") say("This device won't let a web app listen here (" + e.error + "). Tap the message box and use the microphone on the keyboard."); };
    one.onend = () => { hearing = null; if (gone.signal.aborted) return; draw(); buttons(); if (words.trim()) { aloud = true; const kept = box.value; box.value = words.trim(); send().then(() => { box.value = kept || box.value; buttons(); }); } };
    try { one.start(); } catch { hearing = null; } buttons();
  }
  buttons(); load().catch(fail);
}

// --- Cards ---
const unlocked = () => document.visibilityState === "visible";   // a page can only be seen and tapped on an unlocked device
function decisionBox(d, after) {
  const answer = yes => act(async () => { await post("/decisions/" + d.decision_id + "/answer", { answer: yes ? "approve" : "deny", unlocked: unlocked() }); await after(); refresh().catch(() => {}); });
  return el("div", { className: "box" }, el("strong", {}, d.title), el("p", { className: "small" }, { accept_result: "Accept the result", trust_label: "Stop asking about this kind of card" }[d.kind] || "Add this card"),
    el("p", { className: "pre" }, d.detail.length > 900 ? d.detail.slice(0, 900) + "…" : d.detail),
    el("div", { className: "buttons" }, button("Approve", answer(true), "main"), button("Deny", answer(false)), d.card_id && place !== "card " + d.card_id && button("Open the card", () => card(d.card_id), "plain")));
}
async function board() {
  const page = show("board", "Cards", button("Add card", addCard, "main"));
  const load = async () => {
    const [cards, decisions] = await Promise.all([get("/cards?limit=200"), get("/decisions?state=pending&limit=50")]);
    if (place !== "board") return;
    page.replaceChildren(...[decisions.decisions.length && el("h2", {}, "Your decision"), ...decisions.decisions.map(d => decisionBox(d, load)),
      ...COLUMNS.flatMap((name, i) => { const rows = cards.cards.filter(c => column(c.status) === i); return rows.length ? [el("h2", {}, name), ...rows.map(c => el("button", { type: "button", className: "row", onclick: () => card(c.card_id) }, el("b", {}, c.title), el("small", {}, [c.label, c.assign_to_agent ? "for an agent" : "for you", ago(c.updated_at)].join(" · "))))] : []; }),
      !cards.cards.length && el("p", { className: "dim" }, "No cards yet.")].filter(Boolean));
  };
  await load().catch(fail);
}
async function card(cardId) {
  const page = show("card " + cardId, "Card", button("All cards", board, "plain"));
  const path = "/cards/" + encodeURIComponent(cardId);
  const load = async () => {
    const [c, open] = await Promise.all([get(path), get("/decisions?state=pending&limit=50")]);
    if (place !== "card " + cardId) return;
    const d = open.decisions.find(x => x.card_id === cardId), change = body => act(async () => { try { await call("PATCH", path, { expected_version: c.version, ...body }); } finally { await load(); } });
    const note = el("textarea", { rows: 2 });
    page.replaceChildren(...[el("h1", { style: "white-space:normal" }, c.title), el("p", { className: "small" }, [COLUMNS[column(c.status)], c.label, c.agent && agentName(c.agent), c.due && "due " + c.due].filter(Boolean).join(" · ")),
      d && decisionBox(d, load),
      ...Object.entries(c.fields).flatMap(([name, value]) => [el("h2", {}, name.replaceAll("_", " ")), el("div", { className: "pre" }, Array.isArray(value) ? value.join(", ") : value)]),
      c.result && el("h2", {}, "Result"), c.result && el("div", { className: "box" }, rendered(c.result)),
      c.result && button("Copy", act(async () => { await navigator.clipboard.writeText(c.result); say("Copied."); })),
      d?.kind === "accept_result" && el("div", {}, field("What should change?", note), button("Send back", act(async () => {
        if (!note.value.trim()) return say("Write what should change.");
        await post("/decisions/" + d.decision_id + "/answer", { answer: "deny", unlocked: unlocked(), note: note.value.trim() });
        const latest = await get(path); await call("PATCH", path, { expected_version: latest.version, assign_to_agent: true }); await load();
      }))),
      el("div", { className: "buttons" }, button(c.assign_to_agent ? "Take it from the agent" : "Give it to an agent", change({ assign_to_agent: !c.assign_to_agent })),
        c.status !== "backlog" && button("Move to the backlog", change({ status: "backlog" })), c.status !== "done" && button("Mark done", change({ status: "done" }))),
      el("h2", {}, "History"), ...c.history.toReversed().map(h => el("p", {}, h.text, el("br"), el("small", { className: "small" }, h.by + " · " + ago(h.at))))].filter(Boolean));
  };
  await load().catch(fail);
}
async function addCard() {
  const page = show("add", "Add card");
  let labels;
  try { labels = (await get("/labels")).labels; } catch (error) { return fail(error); }
  if (place !== "add") return;
  const title = el("textarea", { rows: 2 }), kind = el("select", {}, labels.map(l => el("option", { value: l.label }, l.title))), about = el("p", { className: "small" }), fields = el("div"), due = el("input", { type: "date" }), assign = el("input", { type: "checkbox" });
  let values = {}, key = id();
  const chosen = () => labels.find(l => l.label === kind.value);
  const input = f => {
    if (f.type === "list" && f.choices.length) {
      const picked = new Set(), list = el("div"), search = el("input", { type: "search", placeholder: "Search" });
      const draw = () => list.replaceChildren(...f.choices.filter(c => (f.choices.length <= 12 || picked.has(c) || search.value.trim()) && c.toLowerCase().includes(search.value.trim().toLowerCase())).slice(0, 60).map(c =>
        el("label", { className: "check" }, el("input", { type: "checkbox", checked: picked.has(c), onchange: e => { e.target.checked ? picked.add(c) : picked.delete(c); values[f.name] = [...picked]; } }), el("span", {}, c))));
      search.oninput = draw; draw();
      return el("fieldset", { className: "box" }, el("legend", {}, f.title + (f.required ? " (required)" : "")), f.choices.length > 12 && search, list);
    }
    return field(f.title + (f.required ? " (required)" : "") + (f.type === "list" ? ", separated by commas" : ""),
      el(f.type === "text" ? "textarea" : "input", { ...(f.type === "text" ? { rows: 2 } : { type: f.type === "date" ? "date" : "text" }), oninput: e => values[f.name] = f.type === "list" ? e.target.value.split(",").map(x => x.trim()).filter(Boolean) : e.target.value.trim() }));
  };
  const settle = () => { const l = chosen(); values = {}; about.textContent = l.description; fields.replaceChildren(...l.fields.map(input)); assign.checked = l.assignee === "agent"; assign.disabled = l.assignee === "person"; };
  kind.value = labels.some(l => l.label === "task") ? "task" : labels[0].label; kind.onchange = settle; settle();
  page.append(field("What needs doing?", title), field("Kind", kind), about, fields, field("Due", due), el("label", { className: "check" }, assign, el("span", {}, "For an agent")),
    button("Add", act(async () => {
      const gap = missing(chosen(), values);
      if (!title.value.trim()) return say("Give the card a title.");
      if (gap) return say("Fill in " + gap.title + ".");
      if (due.value && !validDay(due.value)) return say("Write the due date as YYYY-MM-DD.");
      try {
        await post("/cards", { submission_key: key, title: title.value.trim(), label: kind.value, fields: Object.fromEntries(Object.entries(values).filter(([, v]) => v.length)), assign_to_agent: assign.checked, ...(due.value && { due: due.value }) });
      } catch (error) { if (error.status) key = id(); throw error; }   // refused, so a corrected card is a new one
      board();
    }), "main"));
}

async function agents() {
  const page = show("agents", "Agents");
  const table = rows => el("dl", {}, rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, String(v))])), n = v => v == null ? "not reported" : v.toLocaleString();
  const draw = s => page.replaceChildren(...[
    s.limits && el("h2", {}, "Cards today"), s.limits && table([["Runs", s.limits.runs_today + " of " + s.limits.runs_per_day], ["Tokens", n(s.limits.tokens_today) + (s.limits.tokens_per_day ? " of " + n(s.limits.tokens_per_day) : "")]]),
    s.limits?.reached && el("p", { className: "warn" }, "The limit is reached. Other cards wait until tomorrow; your chats go on."),
    ...s.agents.flatMap(a => [el("h2", {}, agentName(a.agent) + ", last " + s.days + " days"), table([["Finished", a.succeeded], ["Failed", a.failed], ["Stopped", a.stopped], ["Tokens in", n(a.input_tokens)], ["Tokens out", n(a.output_tokens)],
      ...(a.cost_usd == null ? [] : [["At API prices, not a bill", "$" + a.cost_usd.toFixed(2)]]), ["Results accepted", a.accepted], ["Sent back", a.sent_back]])]),
    s.trust.length && el("h2", {}, "Results that wait for you"),
    ...s.trust.map(t => el("div", { className: "box" }, el("b", {}, t.title + " · " + agentName(t.agent)), el("p", { className: "small" }, t.trusted ? "Finishes without asking you." : `Asks you. ${t.accepted_in_a_row} of ${t.needed} accepted in a row.`),
      t.trusted && button("Ask me again", act(async () => draw(await post("/agents/trust", { label: t.label, agent: t.agent, trusted: false })))))),
    !s.agents.length && el("p", { className: "dim" }, "No agent has run yet.")].filter(Boolean));
  try { draw(await get("/agents")); } catch (error) { fail(error); }
}

// --- Notes ---
async function notes() {
  const page = show("notes", "Notes", button("New note", () => write(), "main"));
  try {
    const found = await get("/notes?limit=50");
    if (place !== "notes") return;
    page.replaceChildren(...found.notes.map(n => el("div", { className: "box" }, el("b", {}, n.title), el("p", { className: "pre" }, n.preview), el("p", { className: "small" }, n.words + " words · " + ago(n.updated_at)),
      el("div", { className: "buttons" }, button("Add to it", act(async () => { if (n.state === "finished") await post("/notes/" + n.note_id + "/reopen", {}); write(n); }))))));
    if (!found.notes.length) page.append(el("p", { className: "dim" }, "No notes yet."));
  } catch (error) { fail(error); }
}
function write(open) {
  const page = show("note", open ? open.title : "New note"), title = el("input"), text = el("textarea", { rows: 10 });
  let note = open?.note_id, sent = 0;
  page.append(...[!open && field("Title", title), field(Recognition ? "Text" : "Text (use the keyboard's microphone to dictate)", text),
    button("Save", act(async () => {
      const words = text.value.trim();
      if (!words) return say("Write something first.");
      note ??= (await post("/notes", title.value.trim() ? { title: title.value.trim() } : {})).note_id;
      const parts = words.match(/[\s\S]{1,3000}(?=\s|$)|[\s\S]{1,3000}/g);
      for (; sent < parts.length; sent++) await post("/notes/" + note + "/chunks", { text: parts[sent].trim() });   // a retry goes on where it stopped
      text.disabled = true;
      await post("/notes/" + note + "/finish", {});
      notes();
    }), "main")].filter(Boolean));
}

document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && store.get("token") && root.classList.contains("two")) refresh().catch(() => {}); });
start();
