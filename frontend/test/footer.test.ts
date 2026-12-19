import { strict as assert } from "node:assert";
import { test } from "node:test";

import { resolveFooter } from "../src/footer.ts";

test("the default, blank and icon-only configurations have no footer", () => {
  assert.equal(resolveFooter({}), null);
  assert.equal(resolveFooter({ copyright: "  ", operator: "\n", privacyUrl: "\t" }), null);
  assert.equal(resolveFooter({ publicSecurityIconUrl: "/badge.png" }), null);
});

test("each public contact field is independent, without implicit branding or a date", () => {
  const operator = resolveFooter({ operator: " Research group " });
  assert.equal(operator?.operator, "Research group");
  assert.equal(operator?.copyright, undefined);
  assert.deepEqual(operator?.filings, []);
  assert.deepEqual(operator?.documents, []);
  assert.equal(resolveFooter({ copyright: "© Example" })?.copyright, "© Example");
  assert.equal(resolveFooter({ contactEmail: " help+site@example.org " })?.contact, "help+site@example.org");
});

test("filing links preserve official display text and use only the digits for the lookup", () => {
  const icp = "示例ICP备00000000号-1";
  const security = "示例公网安备 00000000000000 号";
  const footer = resolveFooter({ icpNumber: icp, publicSecurityNumber: security, publicSecurityIconUrl: "/badge.png" });
  assert.deepEqual(footer?.filings, [
    { label: icp, href: "https://beian.miit.gov.cn/" },
    { label: security, href: "https://beian.mps.gov.cn/#/query/webSearch?code=00000000000000", icon: "/badge.png" },
  ]);
  assert.equal(resolveFooter({ publicSecurityNumber: security, publicSecurityIconUrl: "https://example.org/icon.svg" })
    ?.filings[0].icon, undefined);
});

test("policy links may use a local document or a web URL, without inserting other links", () => {
  assert.deepEqual(resolveFooter({
    privacyUrl: "/legal/privacy.pdf", licenseUrl: " https://example.org/license#notice ",
  })?.documents, [
    { kind: "privacy", href: "/legal/privacy.pdf" },
    { kind: "license", href: "https://example.org/license#notice" },
  ]);
});

test("unsafe links, header injection and credentials are not rendered", () => {
  for (const termsUrl of [
    "javascript:alert(1)", "data:text/html,unsafe", "//example.org", "/\\example.org", "https://",
    "https://a:b@example.org/", "/\n/invalid", "file:///notice",
  ]) assert.equal(resolveFooter({ termsUrl }), null);
  for (const contactEmail of ["a@b?subject=x", "bad@host\nBcc:a@b", "bad@host%0d", "not-an-email"]) {
    assert.equal(resolveFooter({ contactEmail }), null);
  }
});
