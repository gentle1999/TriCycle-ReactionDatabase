import { ui } from "@/i18n";
import { resolveFooter } from "./footer";

const configured = (value: string | undefined, fallback: string): string => value?.trim() || fallback;

export const frontendAppName = configured(import.meta.env.VITE_APP_NAME, "Example Chemistry Database");
export const frontendBrandName = configured(import.meta.env.VITE_BRAND_NAME, "Example Research Platform");
export function frontendTagline(): string {
  const tagline = import.meta.env.VITE_APP_TAGLINE?.trim();
  return !tagline || tagline === "计算数据浏览器" ? ui("defaultTagline") : tagline;
}
export const mcpServerName = configured(
  import.meta.env.VITE_MCP_SERVER_NAME,
  "example-chemistry-database",
);

export const siteFooter = resolveFooter({
  operator: import.meta.env.VITE_FOOTER_OPERATOR,
  copyright: import.meta.env.VITE_FOOTER_COPYRIGHT,
  contactEmail: import.meta.env.VITE_FOOTER_CONTACT_EMAIL,
  icpNumber: import.meta.env.VITE_FOOTER_ICP_NUMBER,
  publicSecurityNumber: import.meta.env.VITE_FOOTER_PUBLIC_SECURITY_NUMBER,
  publicSecurityIconUrl: import.meta.env.VITE_FOOTER_PUBLIC_SECURITY_ICON_URL,
  privacyUrl: import.meta.env.VITE_FOOTER_PRIVACY_URL,
  termsUrl: import.meta.env.VITE_FOOTER_TERMS_URL,
  licenseUrl: import.meta.env.VITE_FOOTER_LICENSE_URL,
});
