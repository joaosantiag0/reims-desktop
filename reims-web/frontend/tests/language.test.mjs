import test from "node:test";
import assert from "node:assert/strict";

import {
  FALLBACK_LANGUAGE,
  LANGUAGE_STORAGE_KEY,
  detectLanguage,
  intlLocale,
  normalizeLanguageTag,
} from "../src/i18n/language.ts";

test("normalizeLanguageTag maps every shipped language variant", () => {
  for (const tag of ["pt", "pt-BR", "pt_BR.UTF-8", "pt-PT", "pt_BR@euro"]) {
    assert.equal(normalizeLanguageTag(tag), "pt_BR", tag);
  }
  for (const tag of ["es", "es-ES", "es_MX", "es_ES.UTF-8"]) {
    assert.equal(normalizeLanguageTag(tag), "es_ES", tag);
  }
  for (const tag of ["en", "en-US", "en-GB", "en_GB.UTF-8"]) {
    assert.equal(normalizeLanguageTag(tag), "en_US", tag);
  }
});

test("normalizeLanguageTag ignores unsupported and empty tags", () => {
  for (const tag of [null, undefined, "", "  ", "fr-FR", "de", "C", "POSIX", "C.UTF-8", "123"]) {
    assert.equal(normalizeLanguageTag(tag), null, String(tag));
  }
});

test("detectLanguage follows the OS/browser language order", () => {
  assert.equal(
    detectLanguage({ languages: ["pt-BR", "en-US"], documentLang: "en" }),
    "pt_BR"
  );
  assert.equal(
    detectLanguage({ languages: ["en-GB"], documentLang: "pt-BR" }),
    "en_US"
  );
  assert.equal(detectLanguage({ languages: ["fr-FR", "es-MX"] }), "es_ES");
});

test("detectLanguage prefers an explicit stored choice", () => {
  assert.equal(
    detectLanguage({ stored: "es_ES", languages: ["en-US"] }),
    "es_ES"
  );
});

test("detectLanguage uses the host system language before the browser", () => {
  assert.equal(
    detectLanguage({
      stored: null,
      system: "en_US",
      languages: ["pt-BR"],
      documentLang: "pt-BR",
    }),
    "en_US"
  );
  assert.equal(
    detectLanguage({ stored: "es_ES", system: "en_US", languages: ["pt-BR"] }),
    "es_ES"
  );
});

test("detectLanguage falls back to English", () => {
  assert.equal(detectLanguage({ stored: null, languages: ["fr-FR"] }), FALLBACK_LANGUAGE);
  assert.equal(FALLBACK_LANGUAGE, "en_US");
});

test("intlLocale returns a BCP-47 tag", () => {
  assert.equal(intlLocale("pt_BR"), "pt-BR");
  assert.equal(intlLocale("en_US"), "en-US");
  assert.equal(intlLocale("es_ES"), "es-ES");
});

test("stored-language key is versioned to discard the legacy override", () => {
  assert.equal(LANGUAGE_STORAGE_KEY, "reims_web_lang_v2");
});
