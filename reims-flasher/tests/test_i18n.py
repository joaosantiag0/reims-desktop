"""Tests ensuring all locale files are synchronized."""
from __future__ import annotations

import json
from pathlib import Path

from reims_flasher.i18n import Translator, t


def test_all_locales_have_identical_keys() -> None:
    locales_dir = Path(__file__).resolve().parent.parent / "src" / "reims_flasher" / "i18n" / "locales"
    files = sorted(locales_dir.glob("*.json"))
    assert {f.stem for f in files} == {"en_US", "es_ES", "pt_BR"}

    key_sets = {}
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        key_sets[f.stem] = set(data.keys())

    base = key_sets["en_US"]
    for lang, keys in key_sets.items():
        assert keys == base, f"Locale {lang} differs from en_US"


def test_translator_switches_languages() -> None:
    tr = Translator.get_instance()
    tr.set_language("pt_BR")
    assert t("step3.flash_btn") == "Gravar Pendrive"
    tr.set_language("en_US")
    assert t("step3.flash_btn") == "Flash USB Drive"
    tr.set_language("es_ES")
    assert t("step3.flash_btn") == "Grabar USB"
