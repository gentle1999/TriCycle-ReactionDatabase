import { ui } from "@/i18n";
import type { UploadBatch } from "@/types";

export function batchStatusLabel(status: UploadBatch["status"]): string {
  return { active: ui("inProgress"), paused: ui("paused"), completed: ui("finished"), cancelled: ui("cancelled") }[status];
}
