// Pure logic, without the page or the network: tested with node (services/gateway/tests/web_core.test.mjs).

export const FINISHED = ["succeeded", "failed", "cancelled", "interrupted"];
export const agentName = p => ({ "claude-agent": "Claude Code", claude: "Claude Code", codex: "Codex", grok: "Grok", scripted: "Scripted demo" })[p] || p;
export const profileName = p => ({ inspect: "Read only", develop: "Read and write", desktop: "Full access", screen: "Screen control" })[p] || p;

/** The one-time secret in what was pasted: the pairing link, the QR code's JSON, or the bare secret. */
export function pairingSecret(text) {
  text = (text || "").trim();
  if (text.startsWith("{")) { try { const v = JSON.parse(text); text = v.chintu === 1 ? String(v.secret) : ""; } catch { return null; } }
  const at = text.indexOf("#pair=");
  if (at >= 0) text = text.slice(at + 6);
  return /^[A-Za-z0-9_-]{16,200}$/.test(text) ? text : null;
}

/** Splits a byte stream's text into events. Feed it pieces; it returns the events completed so far. */
export function eventReader() {
  let rest = "";
  return piece => {
    rest += piece;
    const found = [];
    for (let at; (at = rest.indexOf("\n")) >= 0;) {
      const line = rest.slice(0, at).replace(/\r$/, "");
      rest = rest.slice(at + 1);
      if (!line.startsWith("data:")) continue;
      try { const event = JSON.parse(line.slice(5)); if (Number.isInteger(event.event_id)) found.push(event); } catch { /* not an event */ }
    }
    return found;
  };
}

/** The reply while it is written: finished blocks, the block still streaming, and the last step. */
export function liveReply() {
  const live = { blocks: [], streaming: "", step: "", last: 0, ended: false };
  live.text = () => [...live.blocks, ...(live.streaming ? [live.streaming] : [])].join("\n\n");
  live.add = event => {
    if (event.event_id <= live.last) return;   // sent again after a reconnect
    live.last = event.event_id;
    const words = event.payload?.text || "";
    if (event.kind === "output_delta") live.streaming += words;
    else if (event.kind === "output") { live.blocks.push(words); live.streaming = ""; }   // the finished block replaces its pieces
    else if (event.kind === "progress") live.step = words;
    else if (["completed", "failed", "cancelled", "interrupted"].includes(event.kind)) live.ended = true;
  };
  return live;
}

export const COLUMNS = ["Waiting on you", "In progress", "Backlog", "Failed", "Done"];
export const column = s => ({ waiting: 0, review: 0, claimed: 1, running: 1, failed: 3, done: 4 })[s] ?? 2;

export function validDay(text) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const day = new Date(text + "T00:00:00Z");
  return !isNaN(day) && day.toISOString().slice(0, 10) === text;
}

/** The first required field that is still empty, or undefined. */
export const missing = (label, values) => label.fields.find(f => f.required && !(values[f.name]?.length));

/** The profiles both the workspace and the agent offer, least first. */
export const profiles = (project, provider) =>
  ["inspect", "develop", "desktop", "screen"].filter(p => project?.execution_profiles.includes(p) && provider?.execution_profiles.includes(p));

/** A reply as blocks and spans to be placed as text, so nothing an agent writes becomes HTML. */
export function blocks(text) {
  return (text || "").split(/^```[^\n]*\n([\s\S]*?)(?:^```[ \t]*$|$(?![\s\S]))/m).flatMap((part, i) => {
    if (i % 2) return [{ code: part.replace(/\n$/, "") }];
    return part.split(/\n{2,}/).filter(p => p.trim()).map(p => {
      const heading = /^#{1,6} (.*)$/.exec(p.trim());
      return { spans: heading ? [{ bold: heading[1] }] : spans(p.replace(/^\n+|\n+$/g, "")) };
    });
  });
}
function spans(text) {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).filter(Boolean).map(s =>
    s.length > 2 && s[0] === "`" && s.endsWith("`") ? { code: s.slice(1, -1) } : s.length > 4 && s.startsWith("**") && s.endsWith("**") ? { bold: s.slice(2, -2) } : { text: s });
}

/** What the owner says in live mode, on its way to the computer: in order, one at a time. Words still growing replace the ones
 *  not sent yet; the end of an utterance is never dropped. `send(message)` may be called again with the same message. */
export function liveWords(send, lost, pause = ms => new Promise(done => setTimeout(done, ms))) {
  const waiting = [];
  let utterance = 1, seq = 0, last = "", ended = false, busy = false;
  async function pump() {
    if (busy) return;
    busy = true;
    for (let failures = 0; waiting.length;) {
      const one = waiting[0];
      try { await send(one); waiting.shift(); failures = 0; } catch (error) {
        if ((error.status && error.status < 500 && error.status !== 429) || ++failures > 8) { ended = true; waiting.length = 0; lost(error); break; }
        await pause(250 * failures);
      }
    }
    busy = false;
  }
  function put(message) {
    const before = waiting.at(-1);
    if (before && !(busy && waiting.length === 1) && before.utterance === message.utterance && !before.final && !message.end) waiting.pop();
    waiting.push(message); pump();
  }
  const words = {
    heard(text, final) {
      text = (text || "").trim().slice(0, 4000) || (final ? last : "");
      if (ended || !text || (!final && text === last)) return;
      put({ utterance, seq: ++seq, text, final }); last = text;
      if (final) { utterance++; seq = 0; last = ""; }
    },
    end() { if (ended) return; words.heard(last, true); put({ utterance, seq: ++seq, text: "", end: true }); ended = true; },
  };
  return words;
}
