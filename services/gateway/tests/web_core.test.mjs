import test from "node:test";
import assert from "node:assert/strict";
import { pairingSecret, eventReader, liveReply, liveWords, validDay, missing, profiles, blocks, column } from "../src/chintu_gateway/web/core.js";

const secret = "aaaabbbb".repeat(4);
test("a pairing code is read from the link, the QR text or itself", () => {
  for (const text of [secret, " " + secret + "\n", "https://box.tail1.ts.net/app/#pair=" + secret, "#pair=" + secret, JSON.stringify({ chintu: 1, secret })]) assert.equal(pairingSecret(text), secret);
  for (const text of ["", null, "short", "{", JSON.stringify({ chintu: 2, secret }), "#pair=<script>aaaaaaaaaaaaaaa"]) assert.equal(pairingSecret(text), null);
});
test("events survive being cut anywhere", () => {
  const event = (n, kind, text) => `id: ${n}\nevent: ${kind}\ndata: ${JSON.stringify({ event_id: n, kind, payload: { text } })}\n\n`;
  const all = ": hello\nretry: 2000\n\nevent: ready\ndata: {\"cursor\":0}\n\n" + event(1, "output_delta", "Hé") + event(2, "output_delta", "llo") + ": keepalive\n\n" + event(3, "output", "Héllo.") + event(4, "completed");
  for (let size = 1; size < 40; size++) {
    const read = eventReader(), live = liveReply();
    for (let i = 0; i < all.length; i += size) read(all.slice(i, i + size)).forEach(live.add);
    assert.deepEqual([live.text(), live.last, live.ended], ["Héllo.", 4, true]);
  }
});
test("an event sent twice counts once", () => {
  const live = liveReply(), e = { event_id: 5, kind: "output_delta", payload: { text: "a" } };
  live.add(e); live.add(e);
  assert.equal(live.text(), "a");
});
test("days, required fields and profiles", () => {
  assert.ok(validDay("2026-12-27")); for (const bad of ["2026-02-30", "27-12-2026", ""]) assert.ok(!validDay(bad));
  const label = { fields: [{ name: "a", required: true }, { name: "b", required: true }] };
  assert.equal(missing(label, { a: "x", b: [] }).name, "b"); assert.equal(missing(label, { a: "x", b: ["y"] }), undefined);
  assert.deepEqual(profiles({ execution_profiles: ["desktop", "inspect"] }, { execution_profiles: ["inspect", "develop", "desktop"] }), ["inspect", "desktop"]);
  assert.deepEqual(["waiting", "running", "backlog", "failed", "done", "new-one"].map(column), [0, 1, 2, 3, 4, 2]);
});
test("a reply keeps every word and turns none into markup", () => {
  assert.deepEqual(blocks("# Title\n\nUse `x` and **y** <b>z</b>\n\n```js\na\n\nb\n```\nend"), [
    { spans: [{ bold: "Title" }] }, { spans: [{ text: "Use " }, { code: "x" }, { text: " and " }, { bold: "y" }, { text: " <b>z</b>" }] }, { code: "a\n\nb" }, { spans: [{ text: "end" }] }]);
  assert.deepEqual(blocks("```\nstill being written"), [{ code: "still being written" }]);
  assert.deepEqual(blocks(""), []);
});

test("live words go in order, the newest first in line, and survive a lost connection", async () => {
  const sent = [], fail = [true];
  const words = liveWords(async m => { if (fail.length) { fail.pop(); throw new Error("offline"); } sent.push(m); }, () => assert.fail("not lost"), async () => {});
  words.heard("open", false); words.heard("open the", false); words.heard("open the files", false); words.heard("Open the files.", true);
  words.heard("then", false); words.end(); words.heard("late", false);
  await new Promise(done => setTimeout(done, 10));
  assert.deepEqual(sent.map(m => [m.utterance, m.text, !!m.final, !!m.end]),
    [[1, "open", false, false], [1, "Open the files.", true, false], [2, "then", true, false], [3, "", false, true]]);
});

test("live words stop when the task no longer listens", async () => {
  let lost = 0;
  const words = liveWords(async () => { throw Object.assign(new Error("gone"), { status: 409 }); }, () => lost++, async () => {});
  words.heard("open", false); await new Promise(done => setTimeout(done, 5)); words.heard("more", true);
  assert.equal(lost, 1);
});
