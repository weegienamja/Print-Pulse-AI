import assert from "node:assert/strict";
import test from "node:test";
import {bufferCamera} from "../../frontend/app/cameraPlayback.ts";

test("hold a playout buffer, tolerate jitter and seek only across a discontinuity", async t => {
  let now = 100, tick, cleared = false, plays = 0, failures = 0;
  let ranges = [[0, 2]], position = 0, seeks = 0;
  t.mock.method(performance, "now", () => now);
  globalThis.window = {
    setInterval(callback) { tick = callback; return 1; },
    clearInterval() { cleared = true; },
  };
  t.after(() => { delete globalThis.window; });
  const video = {
    paused: true, seeking: false, playbackRate: 1,
    get currentTime() { return position; },
    set currentTime(value) { seeks++; position = value; },
    get buffered() {
      return {length: ranges.length, start: i => ranges[i][0], end: i => ranges[i][1]};
    },
    async play() { plays++; this.paused = false; },
    pause() { this.paused = true; },
  };
  const stop = bufferCamera(video, () => {}, () => { failures++; });
  const advance = async () => { now += 350; tick(); await new Promise(resolve => setImmediate(resolve)); };
  await advance();
  assert.equal(plays, 0);
  ranges = [[0, 4.1]];
  await advance();
  assert.equal(plays, 1);
  for (let i = 0; i < 36; i++) {
    position += video.playbackRate * 0.35;
    if (i % 4 === 0) ranges[0][1] += 1.25;
    await advance();
  }
  assert.equal(plays, 1);
  assert.equal(seeks, 0);
  position = ranges[0][1] - 0.1;
  await advance();
  assert.ok(video.paused);
  ranges.push([30, 34.5]);
  await advance();
  assert.equal(seeks, 0);
  ranges[1][1] = 35.5;
  await advance();
  assert.equal(plays, 2);
  assert.equal(position, 30);
  assert.equal(seeks, 1);
  assert.equal(failures, 0);
  now += 26000;
  await advance();
  assert.equal(failures, 1);
  stop();
  assert.ok(cleared);
});
