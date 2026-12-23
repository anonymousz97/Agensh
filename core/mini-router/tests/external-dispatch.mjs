import test from "node:test";
import assert from "node:assert/strict";
import { Dispatcher } from "../dist/dispatcher.js";

test("an external dispatcher owns all prompt, resume and worker restart decisions", async () => {
  const forbidden = new Proxy({}, {
    get(_target, key) {
      throw Error("Unsolicited access to " + String(key));
    },
  });
  const options = {
    agent: "worker", groupMessageDirectory: ".", receipts: forbidden,
    externalDispatch: true, state: forbidden, channel: forbidden, board: forbidden,
  };
  const sidecar = new Dispatcher(options);
  assert.deepEqual(await sidecar.tick(), { dispatched: 0 });
  await sidecar.dispatchSpecific([{ id: 1, payload: { summary: "CLAIM #1" } }]);
  const team = new Dispatcher({ ...options, externalDispatch: false });
  await assert.rejects(team.tick(), /restartRequest/);
});
