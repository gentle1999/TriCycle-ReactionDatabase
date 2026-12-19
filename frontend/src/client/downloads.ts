import { apiUrl, checkResponse, csrfHeaders } from "./http";

type CalculationExportOptions = {
  projectId?: string;
  organizationId?: string;
} & (
  | { dataset: "files" | "frames"; selection: "scope" }
  | { dataset: "files" | "frames"; selection: "files"; ids: string[] }
  | { dataset: "frames"; selection: "frames"; ids: string[] }
);

// A native attachment response streams directly to disk, including for large projects.
export function downloadCalculationInfo(options: CalculationExportOptions): void {
  if (options.selection !== "scope" && !options.ids.length) return;
  const form = document.createElement("form");
  form.method = "post";
  form.action = apiUrl("/api/workspace/calculations.jsonl");
  form.hidden = true;
  function add(name: string, value: string) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.append(input);
  }
  for (const [name, value] of Object.entries(csrfHeaders())) add(name, value);
  add("dataset", options.dataset);
  add("selection", options.selection);
  if (options.projectId) add("project_id", options.projectId);
  if (options.organizationId) add("organization_id", options.organizationId);
  if (options.selection !== "scope") {
    for (const id of new Set(options.ids)) add("record_ids", id);
  }
  document.body.append(form);
  try {
    form.submit();
  } finally {
    form.remove();
  }
}

export type ArtifactBatchDownloadPhase = "preparing" | "downloading" | "complete";

export interface ArtifactBatchDownloadProgress {
  phase: ArtifactBatchDownloadPhase;
  receivedBytes: number;
  totalBytes: number | null;
}

function archiveFilename(response: Response): string {
  const disposition = response.headers.get("content-disposition") ?? "";
  const encodedFilename = disposition.match(/filename\*=(?:UTF-8'')?([^;]+)/i)?.[1];
  if (encodedFilename) {
    try {
      return decodeURIComponent(encodedFilename.trim().replace(/^"|"$/g, ""));
    } catch {
      // Fall through to the plain filename when the header is malformed.
    }
  }
  const plainFilename = disposition.match(/filename="([^"]+)"|filename=([^;]+)/i);
  return plainFilename?.[1] ?? plainFilename?.[2]?.trim() ?? "artifacts.zip";
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export async function submitArtifactBatchDownload(
  ids: string[],
  projectId: string,
  onProgress?: (progress: ArtifactBatchDownloadProgress) => void,
): Promise<void> {
  onProgress?.({ phase: "preparing", receivedBytes: 0, totalBytes: null });

  const body = new URLSearchParams();
  for (const id of ids) body.append("artifact_ids", id);
  const response = await fetch(
    apiUrl(
      `/api/artifacts/batch-download/form?project_id=${encodeURIComponent(projectId)}`,
    ),
    {
      method: "POST",
      headers: {
        accept: "application/zip",
        "content-type": "application/x-www-form-urlencoded",
        ...csrfHeaders(),
      },
      body,
      credentials: "include",
    },
  );

  await checkResponse(response);

  const contentLength = response.headers.get("content-length");
  const parsedTotalBytes = contentLength === null ? Number.NaN : Number(contentLength);
  const totalBytes = Number.isFinite(parsedTotalBytes) && parsedTotalBytes >= 0
    ? parsedTotalBytes
    : null;
  onProgress?.({ phase: "downloading", receivedBytes: 0, totalBytes });

  const chunks: BlobPart[] = [];
  let receivedBytes = 0;
  if (response.body) {
    const reader = response.body.getReader();
    while (true) {
      const result = await reader.read();
      if (result.done) break;
      if (!result.value) continue;
      chunks.push(result.value);
      receivedBytes += result.value.byteLength;
      onProgress?.({ phase: "downloading", receivedBytes, totalBytes });
    }
  } else {
    const blob = await response.blob();
    chunks.push(blob);
    receivedBytes = blob.size;
    onProgress?.({ phase: "downloading", receivedBytes, totalBytes: totalBytes ?? blob.size });
  }

  triggerBlobDownload(
    new Blob(chunks, { type: response.headers.get("content-type") ?? "application/zip" }),
    archiveFilename(response),
  );
  onProgress?.({
    phase: "complete",
    receivedBytes,
    totalBytes: totalBytes ?? receivedBytes,
  });
}

export function artifactDownloadUrl(id: string, projectId?: string): string {
  return apiUrl(
    `/api/artifacts/${encodeURIComponent(id)}/download${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`,
  );
}

export function scientificArrayDownloadUrl(id: string, projectId?: string): string {
  return apiUrl(
    `/api/scientific-arrays/${encodeURIComponent(id)}.npy${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`,
  );
}
