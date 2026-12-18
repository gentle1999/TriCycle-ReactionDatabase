import { currentLocale, i18n, ui } from "@/i18n";

export function labelFor(value: string | null | undefined): string {
  if (!value) return i18n.global.t("common.none");
  for (const group of ["roles", "artifacts", "statuses"]) {
    const key = group + "." + value;
    if (i18n.global.te(key)) return i18n.global.t(key);
  }
  return value.replaceAll("_", " ");
}

export function formatEnergy(value: number | null | undefined): string {
  return formatNumber(value, 6);
}

export function formatReactionNumber(value: number | null | undefined): string {
  return formatNumber(value, 2);
}

export function formatProtocolLevel(
  level: readonly (string | null)[] | null | undefined,
): string {
  if (!level?.length) return ui("unspecified");
  const method = level[3] || level[1] || level[2] || level[0] || "";
  const basis = level[4] || "";
  if (method && basis) return `${method}/${basis}`;
  return method || basis || ui("unspecified");
}

export function formatNumber(
  value: number | null | undefined,
  digits = 4,
): string {
  if (value === null || value === undefined) return i18n.global.t("common.none");
  return new Intl.NumberFormat(currentLocale(), {
    useGrouping: false,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return i18n.global.t("common.none");
  const units = ["B", "KiB", "MiB", "GiB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  const digits = size >= 10 || unit === 0 ? 0 : 1;
  const formatted = new Intl.NumberFormat(currentLocale(), {
    useGrouping: false,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(size);
  return `${formatted} ${units[unit]}`;
}

/** Format a non-negative runtime without implying that frame times sum to it. */
export function formatDurationSeconds(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return i18n.global.t("common.none");
  }
  const seconds = Math.max(0, value);
  const parts: string[] = [];
  let remainder = seconds;

  if (remainder >= 86_400) {
    const days = Math.floor(remainder / 86_400);
    parts.push(`${days} d`);
    remainder -= days * 86_400;
  }
  if (remainder >= 3_600) {
    const hours = Math.floor(remainder / 3_600);
    parts.push(`${hours} h`);
    remainder -= hours * 3_600;
  }
  if (remainder >= 60) {
    const minutes = Math.floor(remainder / 60);
    parts.push(`${minutes} m`);
    remainder -= minutes * 60;
  }

  if (remainder > 0 || parts.length === 0) {
    const digits = Number.isInteger(remainder) ? 0 : remainder < 10 ? 2 : 1;
    parts.push(`${formatNumber(remainder, digits)} s`);
  }
  return parts.join(" ");
}

export function shortId(value: string | null | undefined): string {
  return value ? `${value.slice(0, 8)}…${value.slice(-4)}` : i18n.global.t("common.none");
}

export function formatDateTime(value: string | number | Date | null | undefined): string {
  if (value === null || value === undefined || value === "") return i18n.global.t("common.none");
  return new Intl.DateTimeFormat(currentLocale(), {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

export function formatDate(value: string | number | Date | null | undefined): string {
  if (value === null || value === undefined || value === "") return i18n.global.t("common.none");
  return new Intl.DateTimeFormat(currentLocale(), { dateStyle: "medium" }).format(new Date(value));
}

export function statusTone(value: string | null | undefined): string {
  if (["converged", "complete", "available", "normal", "success", "ok"].includes(value ?? "")) {
    return "ok";
  }
  if (["failed", "error", "unavailable"].includes(value ?? "")) return "bad";
  if (["partial", "filtered"].includes(value ?? "")) return "warn";
  return "neutral";
}
