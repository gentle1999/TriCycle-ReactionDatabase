import { strict as assert } from "node:assert";
import { test } from "node:test";
import { matchLocale, setLocale, ui, useMessage } from "../src/i18n.ts";
import en from "../src/locales/en-US.json" with { type: "json" };
import zh from "../src/locales/zh-CN.json" with { type: "json" };

test("system locales follow browser preference order and match language variants", () => {
  assert.equal(matchLocale(["zh-Hant-TW", "en-US"]), "zh-CN");
  assert.equal(matchLocale(["en-GB", "zh-CN"]), "en-US");
  assert.equal(matchLocale(["fr-FR", "ZH_hk", "en"]), "zh-CN");
  assert.equal(matchLocale(["ja-JP"]), "en-US");
  assert.equal(matchLocale([]), "en-US");
});

test("both UI catalogs have the same keys and render every placeholder", () => {
  assert.deepEqual(Object.keys(en).sort(), Object.keys(zh).sort());
  const placeholders = (text: string) => text.match(/\{\d+\}/g)?.sort() ?? [];
  for (const key of Object.keys(zh) as Array<keyof typeof zh>) {
    assert.deepEqual(placeholders(zh[key]), placeholders(en[key]), key);
    assert.doesNotMatch(en[key], /\p{Script=Han}/u, key);
  }
  for (const [language, catalog] of [["zh-CN", zh], ["en-US", en]] as const) {
    setLocale(language);
    for (const key of Object.keys(catalog) as Array<keyof typeof zh>) {
      const text = catalog[key];
      assert.ok(text.trim(), key);
      const args = placeholders(text).map((_, i) => `value-${i}`);
      assert.equal(ui(key, ...args), text.replace(/\{(\d+)\}/g, (_, i) => args[i]), key);
    }
  }
});

test("notifications follow the active locale while user and server content stays intact", () => {
  const name = "反应+test@lab{0}.log";
  const message = useMessage("");
  setLocale("zh-CN");
  message.value = () => ui("deleted", name);
  assert.equal(message.value, "已删除：" + name);
  setLocale("en-US");
  assert.equal(message.value, `Deleted “${name}”`);
  message.value = name;
  setLocale("zh-CN");
  assert.equal(message.value, name);
});
