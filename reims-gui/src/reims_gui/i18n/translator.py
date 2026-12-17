from __future__ import annotations
import json
import locale
import logging
import os
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

# Languages shipped in locales/. Any system language outside this list falls
# back to English (the project's default language).
SUPPORTED_LANGUAGES = ("en_US", "pt_BR", "es_ES")
FALLBACK_LANGUAGE = "en_US"

_UNSET = object()


def normalize_language_tag(tag: Optional[str]) -> Optional[str]:
    """Maps a system language tag (``pt-BR.UTF-8``, ``es_ES@euro``, ...) to a
    supported locale code, or ``None`` when the language is not shipped.

    Only the base language is considered: every Portuguese variant maps to
    ``pt_BR``, every Spanish variant to ``es_ES`` and every English variant
    (``en_GB``, ``en``, ...) to ``en_US``.
    """
    if not tag:
        return None
    cleaned = tag.strip().split(".")[0].split("@")[0].replace("-", "_")
    if not cleaned:
        return None
    base = cleaned.split("_")[0].lower()
    if not base.isalpha() or len(base) < 2:
        # Includes the "C"/"POSIX" pseudo-locales.
        return None
    if base == "pt":
        return "pt_BR"
    if base == "es":
        return "es_ES"
    if base == "en":
        return "en_US"
    return None


def language_from_accept_header(header: Optional[str]) -> Optional[str]:
    """Picks the best supported language from an ``Accept-Language`` header.

    ``q`` weights are honoured (highest first); unknown or wildcard entries are
    skipped. Returns ``None`` when nothing supported is listed.
    """
    if not header:
        return None
    ranked: List[tuple[float, str]] = []
    for part in header.split(","):
        bits = part.split(";")
        tag = bits[0].strip()
        if not tag:
            continue
        quality = 1.0
        for bit in bits[1:]:
            bit = bit.strip()
            if bit.startswith("q="):
                try:
                    quality = float(bit[2:])
                except ValueError:
                    quality = 1.0
        if tag != "*":
            ranked.append((quality, tag))
    for _, tag in sorted(ranked, key=lambda item: item[0], reverse=True):
        lang = normalize_language_tag(tag)
        if lang:
            return lang
    return None


def _system_locale_name() -> Optional[str]:
    """Return the C library's message locale (``LC_MESSAGES``).

    ``locale.getlocale()`` defaults to ``LC_CTYPE``, which only describes
    character classification and is frequently pinned to another language by
    the keyboard/session setup (for example ``LC_CTYPE=pt_BR.UTF-8`` on an
    English desktop). Reading that category as the UI language would wrongly
    override ``LANG``/``LC_MESSAGES`` when no session variable is present.
    """
    try:
        category = getattr(locale, "LC_MESSAGES", locale.LC_CTYPE)
        name = locale.getlocale(category)[0]
    except Exception:  # pragma: no cover - platform dependent
        return None
    return name if isinstance(name, str) else None


def detect_system_language(
    env: Optional[Mapping[str, str]] = None,
    system_locale: object = _UNSET,
) -> str:
    """Returns the supported locale that matches the OS language.

    Environment variables are checked in glibc priority order (``LANGUAGE``
    is a colon-separated preference list), then the C library locale. An
    unrecognized language (for example ``fr_FR``) falls back to English so the
    UI never silently switches to a language the user does not read.
    """
    environ = os.environ if env is None else env
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG", "LC_CTYPE"):
        raw = environ.get(var)
        if not raw:
            continue
        for candidate in raw.split(":"):
            lang = normalize_language_tag(candidate)
            if lang:
                return lang

    if system_locale is _UNSET:
        system_locale = _system_locale_name()
    lang = normalize_language_tag(system_locale if isinstance(system_locale, str) else None)
    return lang or FALLBACK_LANGUAGE


class Translator:
    """Manages translations and language switching."""

    _instance: Optional[Translator] = None

    def __init__(self, default_lang: Optional[str] = None):
        self.locales_dir = Path(__file__).parent / "locales"
        self._current_lang = self._resolve_initial_language(default_lang)
        self._translations: Dict[str, Dict[str, str]] = {}
        self._observers: List[Callable[[str], None]] = []
        self._load_all_languages()

    @classmethod
    def get_instance(cls) -> Translator:
        if cls._instance is None:
            cls._instance = Translator()
        return cls._instance

    @staticmethod
    def _resolve_initial_language(default_lang: Optional[str]) -> str:
        explicit = normalize_language_tag(default_lang) if default_lang else None
        if explicit:
            return explicit
        return detect_system_language()

    def _detect_system_language(self) -> str:
        return detect_system_language()

    def _load_all_languages(self) -> None:
        for file in self.locales_dir.glob("*.json"):
            lang_code = file.stem
            try:
                with open(file, "r", encoding="utf-8") as f:
                    self._translations[lang_code] = json.load(f)
            except Exception as e:
                logger.error(f"Error loading locale {lang_code}: {e}")

    @property
    def current_language(self) -> str:
        return self._current_lang

    def set_language(self, lang_code: str) -> None:
        if lang_code in self._translations:
            self._current_lang = lang_code
            for observer in self._observers:
                observer(lang_code)

    def subscribe(self, callback: Callable[[str], None]) -> None:
        if callback not in self._observers:
            self._observers.append(callback)

    def translate(self, key: str, **kwargs) -> str:
        val = self._lookup(self._translations.get(self._current_lang, {}), key)
        if val is None:
            # Fallback to en_US or return key
            val = self._lookup(self._translations.get("en_US", {}), key)
        if val is None:
            val = key
        if kwargs:
            try:
                return val.format(**kwargs)
            except Exception:
                return val
        return val

    @staticmethod
    def _lookup(data: Dict[str, str], key: str):
        """Resolve a translation key, supporting flat keys first and
        dotted nested keys (e.g. ``header.settings`` -> ``data["header"]["settings"]``)
        as fallback."""
        val = data.get(key)
        if val is not None:
            return val
        if "." in key:
            node: object = data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return None
                node = node[part]
            if isinstance(node, str):
                return node
        return None


def t(key: str, **kwargs) -> str:
    """Helper shortcut for translate."""
    return Translator.get_instance().translate(key, **kwargs)
