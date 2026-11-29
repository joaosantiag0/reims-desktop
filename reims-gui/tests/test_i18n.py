"""Unit tests for the Translator and localization dictionaries."""

import unittest
from reims_gui.i18n.translator import Translator, t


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


if __name__ == "__main__":
    unittest.main()
