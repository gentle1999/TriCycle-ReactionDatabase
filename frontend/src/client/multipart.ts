import type { UploadBatchItem } from "@/types";
import { ApiError, apiUrl, csrfHeaders, retryAfterSeconds } from "./http";

type ProgressHandler = (loaded: number, total: number) => void;

// XHR supplies upload progress, while fetch handles ordinary API calls.
function sendFiles<T>(
  path: string,
  form: FormData,
  size: number,
  onProgress: ProgressHandler,
  signal?: AbortSignal,
): Promise<T> {
  return new Promise((resolve, reject) => {
    // Aborting an XHR before send() does not dispatch its abort event.
    signal?.throwIfAborted();
    const request = new XMLHttpRequest();
    const abort = () => request.abort();
    request.open("POST", apiUrl(path));
    request.withCredentials = true;
    request.responseType = "json";
    request.setRequestHeader("accept", "application/json");
    for (const [name, value] of Object.entries(csrfHeaders())) request.setRequestHeader(name, value);
    request.upload.addEventListener("progress", event => {
      onProgress(event.loaded, event.lengthComputable ? event.total : size);
    });
    request.addEventListener("load", () => {
      if (request.status < 200 || request.status >= 300) {
        reject(new ApiError(
          request.status,
          request.response?.detail || request.statusText || "upload failed",
          retryAfterSeconds(request.getResponseHeader("retry-after")),
        ));
      } else if (request.response === null) {
        reject(new ApiError(request.status, "Invalid upload response"));
      } else {
        resolve(request.response);
      }
    });
    request.addEventListener("error", () => reject(new ApiError(request.status, request.statusText || "network error")));
    request.addEventListener("abort", () => reject(new DOMException("Upload aborted", "AbortError")));
    request.addEventListener("loadend", () => signal?.removeEventListener("abort", abort));
    signal?.addEventListener("abort", abort, { once: true });
    request.send(form);
  });
}

export function uploadBatchFile(
  batchId: string,
  clientFileId: string,
  file: File,
  onProgress: ProgressHandler,
  signal?: AbortSignal,
) {
  const form = new FormData();
  form.set("file", file, file.name);
  const path = `/api/upload-batches/${encodeURIComponent(batchId)}/files/${encodeURIComponent(clientFileId)}`;
  return sendFiles<UploadBatchItem>(path, form, file.size, onProgress, signal);
}

export function uploadBatchFiles(
  batchId: string,
  inputs: Array<{ clientFileId: string; file: File }>,
  onProgress: ProgressHandler,
  signal?: AbortSignal,
) {
  const form = new FormData();
  let bytes = 0;
  for (const { clientFileId, file } of inputs) {
    form.append("client_file_ids", clientFileId);
    form.append("files", file, file.name);
    bytes += file.size;
  }
  const path = `/api/upload-batches/${encodeURIComponent(batchId)}/files`;
  return sendFiles<UploadBatchItem[]>(path, form, bytes, onProgress, signal);
}
