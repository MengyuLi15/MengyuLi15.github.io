import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "generate_paper_push", ROOT / "scripts" / "generate_paper_push.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

VALIDATOR_SPEC = importlib.util.spec_from_file_location(
    "validate_paper_push_dois", ROOT / "scripts" / "validate_paper_push_dois.py"
)
VALIDATOR = importlib.util.module_from_spec(VALIDATOR_SPEC)
sys.modules[VALIDATOR_SPEC.name] = VALIDATOR
VALIDATOR_SPEC.loader.exec_module(VALIDATOR)


class LanguageFilterTests(unittest.TestCase):
    def test_excludes_non_latin_journal_and_non_english_language(self):
        from datetime import date
        for item in (
            {"DOI": "10.1/test", "container-title": ["Проблемы ботаники"]},
            {"DOI": "10.1/test", "container-title": ["Journal"], "language": "ru"},
        ):
            self.assertIsNone(MODULE.paper_from_crossref_item(item, date(2026, 12, 2)))

    def test_unicode_journal_validation(self):
        self.assertTrue(VALIDATOR.journal_matches("Проблемы ботаники", "Проблемы ботаники"))
        self.assertFalse(VALIDATOR.journal_matches("Проблемы ботаники", "Другой журнал"))


class TranslationTests(unittest.TestCase):
    def test_translation_chunks_keep_short_sentences(self):
        text = "Short sentence. This is a longer sentence that must also be retained."
        self.assertEqual(" ".join(MODULE.translation_chunks(text)), text)

    def test_partial_translation_is_retried_by_sentence(self):
        source = (
            "This first English sentence is deliberately long enough to trigger residue detection. "
            "This second English sentence is also deliberately long enough for the same check."
        )
        responses = [
            [[[source, source]]],
            [[["这是第一句完整的中文翻译。", source]]],
            [[["这是第二句完整的中文翻译。", source]]],
        ]
        with patch.object(MODULE, "http_json", side_effect=responses), patch.object(
            MODULE.time, "sleep"
        ):
            translated = MODULE.translate_to_chinese(source)
        self.assertEqual(translated, "这是第一句完整的中文翻译。 这是第二句完整的中文翻译。")
        self.assertFalse(MODULE.has_excessive_english(translated))

    def test_excessive_english_is_detected(self):
        mixed = (
            "摘要：这是一小段中文。 This paragraph remains substantially in English and "
            "contains enough untranslated words to represent the production regression."
        )
        self.assertTrue(MODULE.has_excessive_english(mixed))
        self.assertTrue(VALIDATOR.has_excessive_english(mixed))

    def test_translation_failure_uses_chinese_fallback_summary(self):
        with patch.object(
            MODULE,
            "translate_to_chinese",
            side_effect=RuntimeError("Chinese abstract translation contains excessive English residue"),
        ):
            summary = MODULE.summary_zh(
                "Machine-learning retrieval of ocean chlorophyll",
                "This abstract remains in English after translation.",
                "machine learning, chlorophyll, ocean color",
            )

        self.assertTrue(summary.startswith("摘要："))
        self.assertFalse(MODULE.has_excessive_english(summary))
        self.assertGreaterEqual(VALIDATOR.sentence_count(summary), 2)


class MetadataEscapingTests(unittest.TestCase):
    def test_crossref_journal_entities_and_whitespace_are_cleaned(self):
        raw = "Environmental Science &amp;\nTechnology"
        self.assertEqual(
            MODULE.best_journal({"container-title": [raw]}),
            "Environmental Science & Technology",
        )

    def test_validator_decodes_generated_scalars_and_quoted_titles(self):
        title = 'Ocean "color" observations'
        journal = "Environmental Science &amp;\nTechnology"
        issue = (
            f'    - title: {MODULE.q(title)}\n'
            f'      journal: {MODULE.q(journal)}\n'
            '      doi: "10.1021/acs.est.6c09405"\n'
        )
        papers = VALIDATOR.parse_papers(issue)
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["title"], title)
        self.assertTrue(VALIDATOR.journal_matches(
            papers[0]["journal"], "Environmental Science & Technology"
        ))
        self.assertFalse(VALIDATOR.journal_matches(papers[0]["journal"], "Nature"))


class DuplicateIssueTests(unittest.TestCase):
    def test_existing_issue_skips_duplicate_generation(self):
        argv = [
            "generate_paper_push.py",
            "--date",
            "2026-07-07",
            "--lookback-days",
            "120",
            "--max-papers",
            "50",
        ]
        with patch.object(sys, "argv", argv), patch.object(
            MODULE, "issue_exists", return_value=True
        ), patch.object(MODULE, "ensure_page") as ensure_page, patch.object(
            MODULE, "collect_candidates"
        ) as collect_candidates, patch.object(
            MODULE, "replace_or_prepend_issue"
        ) as replace_issue:
            self.assertEqual(MODULE.main(), 0)

        ensure_page.assert_called_once_with("2026-07-07")
        collect_candidates.assert_not_called()
        replace_issue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
