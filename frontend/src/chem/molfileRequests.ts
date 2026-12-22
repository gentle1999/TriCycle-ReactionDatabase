type FetchMolfile = (path: string, projectId?: string, signal?: AbortSignal) => Promise<string>;

interface Request {
  controller: AbortController;
  result: Promise<string>;
  readers: number;
}

// Share only concurrent reads of the same project-scoped source. Each viewer
// parses its own copy because ChemDoodle mutates coordinates during playback.
export function shareMolfileRequests(fetchMolfile: FetchMolfile): FetchMolfile {
  const pending = new Map<string, Request>();

  return async (path, projectId, signal) => {
    signal?.throwIfAborted();
    const key = JSON.stringify([projectId, path]);
    let request = pending.get(key);
    if (!request) {
      const controller = new AbortController();
      const result = fetchMolfile(path, projectId, controller.signal).finally(() => {
        if (pending.get(key)?.controller === controller) pending.delete(key);
      });
      request = { controller, result, readers: 0 };
      pending.set(key, request);
    }
    const shared = request;
    shared.readers++;
    return new Promise<string>((resolve, reject) => {
      function abort(): void {
        if (--shared.readers === 0 && pending.get(key) === shared) {
          pending.delete(key);
          shared.controller.abort();
        }
        reject(signal?.reason);
      }
      signal?.addEventListener("abort", abort, { once: true });
      shared.result.then(resolve, reject).finally(() => signal?.removeEventListener("abort", abort));
    });
  };
}
