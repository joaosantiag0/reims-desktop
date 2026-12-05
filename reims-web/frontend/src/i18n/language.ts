export type LangCode = "en_US" | "pt_BR" | "es_ES";

export const SUPPORTED_LANGUAGES: LangCode[] = ["en_US", "pt_BR", "es_ES"];
export const FALLBACK_LANGUAGE: LangCode = "en_US";

/** localStorage key used when the user explicitly picks a language. */
export const LANGUAGE_STORAGE_KEY = "reims_web_lang";

/** Maps an OS/browser language tag (``pt-BR``, ``en-GB``, ``es_MX``) to a
 * shipped locale, or ``null`` when the language is not available. Mirrors the
 * Python ``normalize_language_tag`` used by ``reims-gui``. */
export function normalizeLanguageTag(tag?: string | null): LangCode | null {
  if (!tag) return null;
  const cleaned = tag.trim().split(".")[0].split("@")[0].replace("-", "_");
  if (!cleaned) return null;
  const base = cleaned.split("_")[0].toLowerCase();
  if (base.length < 2 || !/^[a-z]+$/.test(base)) return null;
  if (base === "pt") return "pt_BR";
  if (base === "es") return "es_ES";
  if (base === "en") return "en_US";
  return null;
}

/** Language to use at startup: an explicit user choice, otherwise the
 * browser/OS language, falling back to English. */
export function detectLanguage(
  options: {
    stored?: string | null;
    languages?: ReadonlyArray<string | undefined>;
    documentLang?: string;
  } = {}
): LangCode {
  const stored =
    options.stored !== undefined ? options.stored : readStoredLanguage();
  const normalizedStored = normalizeLanguageTag(stored);
  if (normalizedStored) return normalizedStored;

  const languages =
    options.languages ??
    (typeof navigator !== "undefined" ? navigator.languages ?? [] : []);
  const candidates: Array<string | undefined> = [
    ...languages,
    typeof navigator !== "undefined" ? navigator.language : undefined,
    options.documentLang ??
      (typeof document !== "undefined" ? document.documentElement.lang : undefined),
  ];
  for (const candidate of candidates) {
    const normalized = normalizeLanguageTag(candidate);
    if (normalized) return normalized;
  }
  return FALLBACK_LANGUAGE;
}

function readStoredLanguage(): string | null {
  try {
    return window.localStorage.getItem(LANGUAGE_STORAGE_KEY);
  } catch {
    /* localStorage may be unavailable (private mode) */
    return null;
  }
}

export function storeLanguage(lang: LangCode): void {
  try {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, lang);
  } catch {
    /* ignore storage failures */
  }
}

/** BCP-47 tag for Intl APIs (numbers, dates). */
export function intlLocale(lang: LangCode): string {
  return lang.replace("_", "-");
}
