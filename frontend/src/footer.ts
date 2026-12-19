export interface FooterSettings {
  operator?: string;
  copyright?: string;
  contactEmail?: string;
  icpNumber?: string;
  publicSecurityNumber?: string;
  publicSecurityIconUrl?: string;
  privacyUrl?: string;
  termsUrl?: string;
  licenseUrl?: string;
}

type DocumentKind = "privacy" | "terms" | "license";

// These values come from the deployment, never from a page's query string.
// Do not allow script URLs, embedded credentials or scheme-relative paths.
function documentUrl(value?: string): string | undefined {
  const href = value?.trim();
  if (!href || /[\\\u0000-\u001f\u007f]/.test(href)) return;
  if (href.startsWith("/") && !href.startsWith("//")) return href;
  if (!/^https?:\/\/[^/]/i.test(href)) return;
  try {
    const url = new URL(href);
    if (!url.username && !url.password) return href;
  } catch {
    return;
  }
}

export function resolveFooter(settings: FooterSettings) {
  const operator = settings.operator?.trim();
  const copyright = settings.copyright?.trim();
  const email = settings.contactEmail?.trim();
  const contact = email && /^[^\s@?#%&,;<>]+@[^\s@?#%&,;<>]+$/.test(email) ? email : undefined;
  const documents: { kind: DocumentKind; href: string }[] = [];
  for (const kind of ["privacy", "terms", "license"] as const) {
    const href = documentUrl(settings[`${kind}Url`]);
    if (href) documents.push({ kind, href });
  }

  const filings: { label: string; href: string; icon?: string }[] = [];
  const icp = settings.icpNumber?.trim();
  if (icp) filings.push({ label: icp, href: "https://beian.miit.gov.cn/" });
  const security = settings.publicSecurityNumber?.trim();
  if (security) {
    const code = security.replace(/\D/g, "");
    const icon = documentUrl(settings.publicSecurityIconUrl);
    filings.push({
      label: security,
      href: code ? `https://beian.mps.gov.cn/#/query/webSearch?code=${code}` : "https://beian.mps.gov.cn/",
      icon: icon?.startsWith("/") ? icon : undefined,
    });
  }
  if (!operator && !copyright && !contact && !documents.length && !filings.length) return null;
  return { operator, copyright, contact, documents, filings };
}
