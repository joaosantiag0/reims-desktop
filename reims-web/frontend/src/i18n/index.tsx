import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  FALLBACK_LANGUAGE,
  type LangCode,
  detectLanguage,
  intlLocale,
  storeLanguage,
} from "./language";

export type { LangCode } from "./language";
export {
  FALLBACK_LANGUAGE,
  SUPPORTED_LANGUAGES,
  detectLanguage,
  intlLocale,
  normalizeLanguageTag,
} from "./language";

type Dictionary = { [key: string]: string | Dictionary };

export type TranslateVars = Record<string, string | number>;

export interface I18nContextValue {
  lang: LangCode;
  /** BCP-47 tag for Intl APIs (numbers, dates). */
  locale: string;
  ready: boolean;
  setLanguage: (lang: LangCode) => void;
  t: (key: string, vars?: TranslateVars) => string;
}

function lookup(data: Dictionary | undefined, key: string): string | undefined {
  if (!data) return undefined;
  const flat = data[key];
  if (typeof flat === "string") return flat;
  if (key.includes(".")) {
    let node: string | Dictionary | undefined = data;
    for (const part of key.split(".")) {
      if (typeof node !== "object" || node === null) return undefined;
      node = node[part];
    }
    if (typeof node === "string") return node;
  }
  return undefined;
}

function format(value: string, vars?: TranslateVars): string {
  if (!vars) return value;
  return value.replace(/\{(\w+)\}/g, (match, name: string) =>
    name in vars ? String(vars[name]) : match
  );
}

const I18nContext = createContext<I18nContextValue | null>(null);

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [lang, setLangState] = useState<LangCode>(() => detectLanguage());
  const [dictionary, setDictionary] = useState<Dictionary>({});
  const [fallback, setFallback] = useState<Dictionary>({});
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setReady(false);
    const load = async () => {
      try {
        const query = `?lang=${encodeURIComponent(lang)}`;
        const response = await fetch(`/api/i18n${query}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = (await response.json()) as { translations?: Dictionary };
        let english: Dictionary = {};
        if (lang !== FALLBACK_LANGUAGE) {
          try {
            const fallbackResponse = await fetch(
              `/api/i18n?lang=${FALLBACK_LANGUAGE}`
            );
            if (fallbackResponse.ok) {
              const fallbackData = (await fallbackResponse.json()) as {
                translations?: Dictionary;
              };
              english = fallbackData.translations ?? {};
            }
          } catch {
            english = {};
          }
        }
        if (!cancelled) {
          setDictionary(data.translations ?? {});
          setFallback(english);
          setReady(true);
        }
      } catch {
        // Keeping ready=true with an empty dictionary shows key names instead
        // of an endless splash screen when the API is unreachable.
        if (!cancelled) {
          setDictionary({});
          setFallback({});
          setReady(true);
        }
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [lang]);

  useEffect(() => {
    document.documentElement.lang = intlLocale(lang);
  }, [lang]);

  const setLanguage = useCallback((next: LangCode) => {
    setLangState(next);
    storeLanguage(next);
  }, []);

  const t = useCallback(
    (key: string, vars?: TranslateVars) => {
      const value = lookup(dictionary, key) ?? lookup(fallback, key) ?? key;
      return format(value, vars);
    },
    [dictionary, fallback]
  );

  const value = useMemo<I18nContextValue>(
    () => ({ lang, locale: intlLocale(lang), ready, setLanguage, t }),
    [lang, ready, setLanguage, t]
  );

  if (!ready) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#090A10] text-slate-400">
        <span className="h-6 w-6 animate-spin rounded-full border-2 border-slate-700 border-t-violet-500" />
      </div>
    );
  }

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const context = useContext(I18nContext);
  if (!context) {
    throw new Error("useI18n must be used inside <I18nProvider>");
  }
  return context;
}
