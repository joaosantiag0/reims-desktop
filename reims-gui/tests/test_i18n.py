"""Unit tests for the Translator and localization dictionaries."""

import os
import unittest
from unittest import mock

from reims_gui.i18n.translator import (
    FALLBACK_LANGUAGE,
    SUPPORTED_LANGUAGES,
    Translator,
    detect_system_language,
    language_from_accept_header,
    normalize_language_tag,
    t,
)


class TestTranslator(unittest.TestCase):

    def test_translator_locales_load(self):
        tr = Translator.get_instance()
        self.assertIn("pt_BR", tr._translations)
        self.assertIn("en_US", tr._translations)
        self.assertIn("es_ES", tr._translations)

    def test_translations_keys_consistency(self):
        tr = Translator.get_instance()
        pt = tr._translations["pt_BR"]
        en = tr._translations["en_US"]
        es = tr._translations["es_ES"]

        for key in pt.keys():
            self.assertIn(key, en, f"Missing key in en_US: {key}")
            self.assertIn(key, es, f"Missing key in es_ES: {key}")

    def test_golden_gate_keys_all_languages(self):
        tr = Translator.get_instance()
        keys = (
            "wizard.release.golden_gate",
            "wizard.field.golden_gate_ipsw",
            "wizard.creation.err_ipsw_required",
            "wizard.creation.err_golden_gate_missing",
            "wizard.review.installer_ipsw",
            "web.create.releaseGoldenGate",
            "web.create.goldenGateIpswLabel",
            "web.create.goldenGateIpswPlaceholder",
            "web.create.goldenGateIpswHint",
            "web.create.goldenGateIpswRequired",
            "web.create.reviewIpsw",
        )
        for lang in ("pt_BR", "en_US", "es_ES"):
            tr.set_language(lang)
            for key in keys:
                self.assertNotEqual(t(key), key, f"{key} missing in {lang}")

    def test_about_credits_keys_all_languages(self):
        tr = Translator.get_instance()
        keys = (
            "header.about",
            "about.tooltip",
            "settings.dialog.tab_about",
            "about.title",
            "about.version",
            "about.description",
            "about.disclaimer",
            "about.credits_heading",
            "about.credits_note",
            "about.credit.reims_desktop_title",
            "about.credit.reims_desktop_desc",
            "about.credit.reims_vgpu_title",
            "about.credit.reims_vgpu_desc",
            "about.credit.tqmane_reims_vgpu_title",
            "about.credit.tqmane_reims_vgpu_desc",
            "about.credit.qemu_reims_vgpu_title",
            "about.credit.qemu_reims_vgpu_desc",
            "about.credit.reims_golden_gate_title",
            "about.credit.reims_golden_gate_desc",
            "about.credit.liberator_title",
            "about.credit.liberator_desc",
            "about.credit.reims_manager_title",
            "about.credit.reims_manager_desc",
            "about.credit.opencore_title",
            "about.credit.opencore_desc",
        )
        for lang in ("pt_BR", "en_US", "es_ES"):
            tr.set_language(lang)
            for key in keys:
                self.assertNotEqual(t(key), key, f"{key} missing in {lang}")

    def test_translate_function_and_switch(self):
        tr = Translator.get_instance()

        tr.set_language("pt_BR")
        self.assertEqual(t("vm.status.running"), "Executando")

        tr.set_language("en_US")
        self.assertEqual(t("vm.status.running"), "Running")

        tr.set_language("es_ES")
        self.assertEqual(t("vm.status.running"), "En ejecución")

    def test_translation_formatting(self):
        tr = Translator.get_instance()
        tr.set_language("pt_BR")
        res = t("dialog.confirm_delete", name="MinhaVM")
        self.assertIn("MinhaVM", res)

    def test_nested_dotted_key_resolution(self):
        tr = Translator.get_instance()
        tr.set_language("pt_BR")
        # Nested dict keys ("header": {"settings": ...}) resolve via dotted path.
        self.assertEqual(t("header.settings"), "⚙️ Configurações")
        self.assertEqual(t("header.power_settings"), "⚡ Energia")

    def test_flat_key_takes_precedence_over_nested(self):
        tr = Translator.get_instance()
        tr.set_language("pt_BR")
        # Flat keys (used by the majority of the codebase) keep working.
        self.assertEqual(t("header.new_vm"), "+ Nova Máquina Virtual")

    def test_missing_key_returns_key(self):
        tr = Translator.get_instance()
        tr.set_language("pt_BR")
        self.assertEqual(t("definitely.not.a.key"), "definitely.not.a.key")
        # Dotted path that walks into a non-string node falls back to the key.
        self.assertEqual(t("header.missing"), "header.missing")

    def test_nested_key_all_languages(self):
        tr = Translator.get_instance()
        for lang in ("pt_BR", "en_US", "es_ES"):
            tr.set_language(lang)
            self.assertNotEqual(
                t("header.settings"), "header.settings",
                f"header.settings not translated in {lang}",
            )

    def test_common_close_all_languages(self):
        tr = Translator.get_instance()
        for lang in ("pt_BR", "en_US", "es_ES"):
            tr.set_language(lang)
            self.assertNotEqual(
                t("common.close"), "common.close",
                f"common.close not translated in {lang}",
            )


class TestNormalizeLanguageTag(unittest.TestCase):
    def test_portuguese_variants(self):
        for tag in ("pt", "pt_BR", "pt-BR", "pt_BR.UTF-8", "pt_PT", "pt_BR@euro"):
            self.assertEqual(normalize_language_tag(tag), "pt_BR", tag)

    def test_spanish_variants(self):
        for tag in ("es", "es_ES", "es-ES", "es_MX", "es_ES.UTF-8"):
            self.assertEqual(normalize_language_tag(tag), "es_ES", tag)

    def test_english_variants(self):
        for tag in ("en", "en_US", "en-GB", "en_GB.UTF-8"):
            self.assertEqual(normalize_language_tag(tag), "en_US", tag)

    def test_unsupported_and_empty_tags(self):
        for tag in (None, "", "  ", "fr_FR", "de", "C", "POSIX", "C.UTF-8", "123"):
            self.assertIsNone(normalize_language_tag(tag), tag)


class TestDetectSystemLanguage(unittest.TestCase):
    def test_english_os_is_not_forced_to_portuguese(self):
        # Regression: the GUI used to default to pt_BR on every OS.
        self.assertEqual(detect_system_language({"LANG": "en_US.UTF-8"}), "en_US")

    def test_language_preference_list_is_honoured(self):
        self.assertEqual(
            detect_system_language({"LANGUAGE": "es_ES:pt_BR", "LANG": "en_US"}),
            "es_ES",
        )

    def test_lc_all_overrides_lang(self):
        self.assertEqual(
            detect_system_language({"LC_ALL": "pt_BR.UTF-8", "LANG": "en_US.UTF-8"}),
            "pt_BR",
        )

    def test_locale_module_is_used_when_env_is_empty(self):
        self.assertEqual(
            detect_system_language({}, system_locale="es_MX.UTF-8"), "es_ES"
        )

    def test_message_locale_is_read_not_lc_ctype(self):
        # Regression: LC_CTYPE=pt_BR on an English desktop (keyboard/session
        # default) must not turn the UI Portuguese when message locale is en.
        import locale as _locale

        seen = []

        def fake_getlocale(category=None):
            seen.append(category)
            if category == getattr(_locale, "LC_MESSAGES", None):
                return ("en_US", "UTF-8")
            return ("pt_BR", "UTF-8")

        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch(
                "reims_gui.i18n.translator.locale.getlocale",
                side_effect=fake_getlocale,
            ):
                self.assertEqual(detect_system_language(), "en_US")
        self.assertIn(getattr(_locale, "LC_MESSAGES", None), seen)

    def test_lang_wins_over_lc_ctype(self):
        self.assertEqual(
            detect_system_language(
                {"LANG": "en_US.UTF-8", "LC_CTYPE": "pt_BR.UTF-8"}
            ),
            "en_US",
        )

    def test_unsupported_language_falls_back_to_english(self):
        self.assertEqual(
            detect_system_language({"LANG": "fr_FR.UTF-8"}, system_locale=None),
            FALLBACK_LANGUAGE,
        )

    def test_real_environment_matches_supported_language(self):
        with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8"}, clear=True):
            self.assertEqual(detect_system_language(), "en_US")
        with mock.patch.dict(os.environ, {"LANG": "pt_BR.UTF-8"}, clear=True):
            self.assertEqual(detect_system_language(), "pt_BR")

    def test_translator_resolves_explicit_language(self):
        self.assertIn(FALLBACK_LANGUAGE, SUPPORTED_LANGUAGES)
        self.assertEqual(Translator._resolve_initial_language("pt-BR.UTF-8"), "pt_BR")
        self.assertEqual(Translator._resolve_initial_language("es_MX"), "es_ES")

    def test_translator_uses_detected_language_by_default(self):
        with mock.patch.dict(os.environ, {"LANG": "en_GB.UTF-8"}, clear=True):
            tr = Translator()
        self.assertEqual(tr.current_language, "en_US")
        self.assertEqual(tr.translate("vm.status.running"), "Running")


class TestAcceptLanguageHeader(unittest.TestCase):
    def test_first_supported_language_wins(self):
        self.assertEqual(language_from_accept_header("pt-BR,pt;q=0.9,en;q=0.8"), "pt_BR")

    def test_quality_values_are_honoured(self):
        self.assertEqual(language_from_accept_header("en;q=0.5,es-MX;q=0.9"), "es_ES")

    def test_unsupported_languages_are_skipped(self):
        self.assertEqual(
            language_from_accept_header("fr-FR,de;q=0.9,en-GB;q=0.8"), "en_US"
        )

    def test_wildcard_and_empty_headers(self):
        self.assertIsNone(language_from_accept_header("*"))
        self.assertIsNone(language_from_accept_header(""))
        self.assertIsNone(language_from_accept_header(None))


if __name__ == "__main__":
    unittest.main()
