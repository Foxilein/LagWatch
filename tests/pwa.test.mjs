import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const staticFiles = new URL("../lagwatch/static/", import.meta.url);
const worker = readFileSync(new URL("sw.js", staticFiles), "utf8");
const manifest = JSON.parse(readFileSync(new URL("manifest.webmanifest", staticFiles), "utf8"));
const origin = "https://lagwatch.example";
const shellPaths = [
  "/",
  "/manifest.webmanifest",
  "/static/app.js",
  "/static/browser-test.js",
  "/static/chart.js",
  "/static/i18n.js",
  "/static/pwa.js",
  "/static/styles.css",
  "/static/logo.svg",
  "/static/apple-touch-icon.png",
  ...manifest.icons.map(({ src }) => src),
];

function runWorker() {
  const handlers = new Map();
  const storage = new Map([
    ["other-app", new Map()],
    ["lagwatch-shell-previous", new Map()],
  ]);
  let claimed = false;
  const networkCalls = [];
  runInNewContext(worker, {
    URL,
    Request,
    fetch: async (request) => {
      networkCalls.push(request.url);
      return "network";
    },
    self: {
      location: new URL(origin),
      clients: { claim: async () => { claimed = true; } },
      addEventListener: (type, handler) => handlers.set(type, handler),
    },
    caches: {
      open: async (name) => {
        if (!storage.has(name)) storage.set(name, new Map());
        const cache = storage.get(name);
        return {
          addAll: async (requests) => {
            for (const request of requests) {
              assert.equal(request.cache, "reload");
              assert.equal(request.redirect, "error");
              cache.set(request.url, "shell");
            }
          },
          match: async (request) => cache.get(request.url),
        };
      },
      keys: async () => Array.from(storage.keys()),
      delete: async (name) => storage.delete(name),
    },
  });
  return {
    storage, networkCalls,
    get claimed() { return claimed; },
    lifecycle(type) {
      let work;
      handlers.get(type)({ waitUntil: (promise) => { work = promise; } });
      assert.ok(work);
      return work;
    },
    fetch(path, method = "GET") {
      let result;
      handlers.get("fetch")({
        request: new Request(new URL(path, origin), { method }),
        respondWith: (response) => { result = response; },
      });
      return result;
    },
  };
}

test("manifest describes a standalone app with correctly sized local PNG icons", () => {
  assert.equal(manifest.display, "standalone");
  assert.equal(manifest.start_url, "/");
  assert.equal(manifest.scope, "/");
  assert.deepEqual(manifest.icons.map(({ sizes, purpose }) => [sizes, purpose]), [
    ["192x192", "any"],
    ["512x512", "any"],
    ["512x512", "maskable"],
  ]);

  for (const { src, sizes, type } of [
    ...manifest.icons,
    { src: "/static/apple-touch-icon.png", sizes: "180x180", type: "image/png" },
  ]) {
    assert.ok(src.startsWith("/static/"));
    assert.equal(type, "image/png");
    const png = readFileSync(new URL(src.slice("/static/".length), staticFiles));
    assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
    assert.equal(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`, sizes);
  }
});

test("worker precaches the local shell and removes only older LagWatch caches", async () => {
  const app = runWorker();
  await app.lifecycle("install");
  await app.lifecycle("activate");

  assert.equal(app.claimed, true);
  assert.equal(app.storage.has("lagwatch-shell-previous"), false);
  assert.equal(app.storage.has("other-app"), true);
  const appCache = [...app.storage.entries()].find(([name]) => name.startsWith("lagwatch-shell-"))[1];
  assert.deepEqual([...appCache.keys()].sort(), shellPaths.map((path) => origin + path).sort());
});

test("worker serves only allowlisted shell GETs and leaves all monitoring traffic alone", async () => {
  const app = runWorker();
  await app.lifecycle("install");

  for (const path of shellPaths) {
    assert.equal(await app.fetch(path), "shell");
  }
  for (const [path, method] of [
    ["/api/health"],
    ["/api/targets"],
    ["/api/targets/1/history"],
    ["/api/targets/1/export.csv"],
    ["/api/browser-probe?nonce=123"],
    ["/api/targets", "POST"],
    ["/api/targets/1", "PUT"],
    ["/api/targets/1", "DELETE"],
    ["/static/styles.css", "POST"],
    ["/static/styles.css?unrecognized"],
    ["/static/unrecognized.js"],
    ["https://another.example/static/styles.css"],
  ]) {
    assert.equal(app.fetch(path, method), undefined);
  }
  assert.deepEqual(app.networkCalls, []);
});
