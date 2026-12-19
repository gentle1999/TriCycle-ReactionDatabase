import { normalizeConcurrency } from "./tasks.ts";

const CONCURRENCY_KEY = "tricycle.uploadConcurrency";
const LAST_BATCH_KEY = "tricycle.lastUploadBatch";

function read(key: string) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // Storage is optional. The active batch is still addressable via its URL.
  }
}

export const lastBatchId = () => read(LAST_BATCH_KEY);
export const rememberBatch = (id: string | null) => write(LAST_BATCH_KEY, id);
export const rememberedConcurrency = () => normalizeConcurrency(read(CONCURRENCY_KEY));
export const rememberConcurrency = (value: number) => write(CONCURRENCY_KEY, String(normalizeConcurrency(value)));
