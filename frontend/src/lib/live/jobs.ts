// Background jobs: with REDIS_URL set, slow uploads and scrutiny runs answer 202 and are polled at GET /jobs/{id}.
// Pure logic (fetch and sleep are injected) so node --test can load it.

export type JobState = {
  job_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  result: unknown;
  error: { status_code: number; detail: unknown } | null;
};

type FetchPath = (path: string) => Promise<Response>;

export type WaitOptions = {
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
  initialDelayMs?: number;
  maxDelayMs?: number;
  timeoutMs?: number;
};

const POLL_RETRIES = 3; // consecutive failed polls tolerated (a restart or a network blip) before giving up

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Poll statusUrl with doubling delays until the job finishes; throws after POLL_RETRIES + 1 failed polls in a row or after timeoutMs. */
export async function waitForJob(fetchPath: FetchPath, statusUrl: string, options: WaitOptions = {}): Promise<JobState> {
  const { sleep = defaultSleep, now = Date.now, initialDelayMs = 500, maxDelayMs = 5000, timeoutMs = 35 * 60_000 } = options;
  const deadline = now() + timeoutMs;
  let delay = initialDelayMs;
  let failures = 0;
  for (;;) {
    let job: JobState | null = null;
    try {
      const response = await fetchPath(statusUrl);
      if (!response.ok) throw new Error(`Could not check the background job (HTTP ${response.status})`);
      job = (await response.json()) as JobState;
      failures = 0;
    } catch (error) {
      if (++failures > POLL_RETRIES) throw error;
    }
    if (job && (job.status === "succeeded" || job.status === "failed")) return job;
    if (now() >= deadline) throw new Error("The job is still processing. Refresh the page later to see its result.");
    await sleep(delay);
    delay = Math.min(delay * 2, maxDelayMs);
  }
}

/** A 202 becomes the Response the inline route would have sent: 200 with the result, or the error status and detail. */
export async function settleJob(fetchPath: FetchPath, response: Response, onQueued?: () => void, options?: WaitOptions): Promise<Response> {
  if (response.status !== 202) return response;
  const { status_url } = (await response.json()) as { status_url: string };
  onQueued?.();
  return followJob(fetchPath, status_url, options);
}

/** The same for a job already started, by its status_url. */
export async function followJob(fetchPath: FetchPath, statusUrl: string, options?: WaitOptions): Promise<Response> {
  const job = await waitForJob(fetchPath, statusUrl, options);
  const headers = { "Content-Type": "application/json" };
  if (job.status === "succeeded") return new Response(JSON.stringify(job.result), { status: 200, headers });
  return new Response(JSON.stringify({ detail: job.error?.detail }), { status: job.error?.status_code ?? 500, headers });
}
