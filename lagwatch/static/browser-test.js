const SAMPLE_COUNT = 12;
const SAMPLE_TIMEOUT_MS = 2500;
const SAMPLE_SPACING_MS = 200;

async function measure(signal) {
  signal.throwIfAborted();
  const request = new AbortController();
  const abortRequest = () => request.abort();
  const timeout = setTimeout(abortRequest, SAMPLE_TIMEOUT_MS);
  signal.addEventListener("abort", abortRequest, { once: true });

  try {
    const started = performance.now();
    const response = await fetch("/api/browser-probe", {
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      signal: request.signal,
    });
    signal.throwIfAborted();
    return response.status === 204 ? performance.now() - started : null;
  } catch {
    signal.throwIfAborted();
    return null;
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", abortRequest);
  }
}

async function waitBetweenSamples(signal) {
  signal.throwIfAborted();
  await new Promise((resolve) => {
    const timeout = setTimeout(finish, SAMPLE_SPACING_MS);
    signal.addEventListener("abort", finish, { once: true });

    function finish() {
      clearTimeout(timeout);
      signal.removeEventListener("abort", finish);
      resolve();
    }
  });
}

function mean(values) {
  return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
}

export async function runBrowserTest({ signal, onProgress }) {
  const samples = [];
  const differences = [];

  for (let index = 0; index < SAMPLE_COUNT; index += 1) {
    const sample = await measure(signal);
    const previous = samples.at(-1);
    if (sample !== null && typeof previous === "number") {
      differences.push(Math.abs(sample - previous));
    }
    samples.push(sample);
    onProgress({ completed: samples.length, total: SAMPLE_COUNT, latestMs: sample });
    if (samples.length < SAMPLE_COUNT) {
      await waitBetweenSamples(signal);
    }
  }

  signal.throwIfAborted();
  const successful = samples.filter((sample) => sample !== null).sort((first, second) => first - second);
  return {
    samples,
    averageMs: mean(successful),
    p95Ms: successful[Math.ceil(successful.length * 0.95) - 1] ?? null,
    jitterMs: mean(differences),
    failed: samples.length - successful.length,
    total: SAMPLE_COUNT,
  };
}
