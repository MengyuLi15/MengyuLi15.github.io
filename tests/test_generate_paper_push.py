import importlib.util
import urllib.parse
from datetime import date
from types import SimpleNamespace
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


sys.path.insert(0, str(ROOT / "scripts"))
import backfill_paper_push as backfill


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


class JournalIdentityTests(unittest.TestCase):
    def test_ranking_does_not_replace_the_published_journal_name(self):
        item = {
            "DOI": "10.1/test", "container-title": ["Nature Communications"],
            "title": ["Marine heatwaves and ocean colour in BGC-Argo phytoplankton observations"],
            "author": [{"given": "A", "family": "Researcher"}],
            "published": {"date-parts": [[2026, 12, 8]]}, "language": "en"
        }
        record = MODULE.paper_from_crossref_item(item, date(2026, 12, 29))
        self.assertEqual(record.group_en, "Nature series")
        self.assertEqual(record.journal, "Nature Communications")

    def test_a_partial_journal_name_cannot_validate_another_title(self):
        self.assertFalse(VALIDATOR.journal_matches("Nature", "Nature Communications"))
        self.assertFalse(VALIDATOR.journal_matches("Oceanography", "Progress in Oceanography"))
        self.assertTrue(VALIDATOR.journal_matches("Journal of Geophysical Research: Oceans",
                                                 "Journal of Geophysical Research – Oceans"))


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


class CrossrefSearchTests(unittest.TestCase):
    def setUp(self):
        for name, value in [
            ("TARGETED_TITLE_TERMS", ["marine phytoplankton"]),
            ("TOPIC_TERMS", ["BGC Argo"]),
            ("_next_search", 0.0),
        ]:
            self.enterContext(patch.object(MODULE, name, value))
        self.enterContext(patch.object(MODULE.time, "sleep"))
        self.enterContext(patch.object(MODULE, "existing_dois", return_value=set()))
        self.enterContext(patch.object(MODULE, "focused_team_author_records", return_value=[]))

    def test_all_search_types_request_full_metadata(self):
        item = {"DOI": "10.1/test", "language": "ru", "container-title": ["Journal"]}
        result = {"message": {"items": [item]}}
        for search, query_key in [
            (MODULE.crossref_title_query, "query.title"),
            (MODULE.crossref_query, "query.bibliographic"),
            (MODULE.crossref_author_query, "query.author"),
        ]:
            with self.subTest(search=search.__name__), patch.object(
                MODULE, "http_json", return_value=result
            ) as get:
                records = search("ocean", date(2026, 11, 20))
                params = urllib.parse.parse_qs(urllib.parse.urlsplit(get.call_args.args[0]).query)
                self.assertNotIn("select", params)
                self.assertEqual(params[query_key], ["ocean"])
                self.assertEqual(params["filter"], ["from-created-date:2026-11-20,type:journal-article"])
                self.assertEqual(records[0]["language"], "ru")
                self.assertIsNone(MODULE.paper_from_crossref_item(records[0], date.today()))

    def test_bad_request_cannot_publish_empty_issue(self):
        with patch.object(sys, "argv", ["generate_paper_push.py", "--force"]), patch.object(
            MODULE, "http_json", side_effect=MODULE.urllib.error.HTTPError(
                "https://api.crossref.org/works", 400, "Bad Request", {}, None
            )
        ), patch.object(MODULE, "replace_or_prepend_issue") as write:
            with self.assertRaisesRegex(RuntimeError, "All 2 Crossref"):
                MODULE.main()
            write.assert_not_called()

    def test_partial_or_malformed_search_is_not_a_valid_empty_day(self):
        with patch.object(MODULE, "http_json", side_effect=[
            {"message": {"items": []}}, {"message": {"error": "invalid response"}}
        ]):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                MODULE.collect_candidates(120, 50)

    def test_valid_empty_results_are_allowed(self):
        with patch.object(MODULE, "http_json", return_value={"message": {"items": []}}):
            self.assertEqual(MODULE.collect_candidates(120, 50), [])

    def test_recovery_keeps_ranked_unique_papers_and_translates_only_selected(self):
        def as_paper(item, today):
            return SimpleNamespace(
                rank=item["rank"], score=10, published="2026-12-01",
                title=item["DOI"], abstract="ocean", tags="ocean", summary_zh=""
            )

        records = [{"DOI": "10.1/first", "rank": 3}, {"DOI": "10.1/best", "rank": 1}]
        with patch.object(MODULE, "http_json", return_value={"message": {"items": records}}), patch.object(
            MODULE, "paper_from_crossref_item", side_effect=as_paper
        ) as convert, patch.object(MODULE, "summary_zh", return_value="摘要") as translate:
            papers = MODULE.collect_candidates(120, 1)
            self.assertEqual([p.title for p in papers], ["10.1/best"])
            self.assertEqual(papers[0].summary_zh, "摘要")
            self.assertEqual(convert.call_count, 2)
            translate.assert_called_once_with("10.1/best", "ocean", "ocean")


class AuthorTests(unittest.TestCase):
    def test_institution_before_person_does_not_replace_first_author(self):
        item = {"author": [{"name": "Ocean Institute"}, {"given": "S.V.", "family": "Vazyulya"}]}
        self.assertEqual(MODULE.authors_from_item(item), "S.V. Vazyulya")
        self.assertEqual(VALIDATOR.crossref_authors(item), ["S.V. Vazyulya"])
        self.assertEqual(MODULE.authors_from_item({"author": [{"name": "Ocean Team"}]}), "Ocean Team")

    def test_rate_limit_pauses_requests_and_retains_english_option(self):
        limit = MODULE.urllib.error.HTTPError("https://example.org", 429, "Too Many Requests", {}, None)
        with patch.object(MODULE, "_translation_resume", 0), patch.object(
            MODULE, "translate_to_chinese", side_effect=limit
        ) as service:
            for _ in range(2):
                self.assertIn("英文", MODULE.summary_zh("Sea", "Original English abstract", "ocean"))
            service.assert_called_once()

    def test_large_queries_do_not_select_language(self):
        with patch.object(MODULE, "http_json", return_value={"message": {"items": []}}) as get:
            MODULE.crossref_query("BGC-Argo", date(2026, 11, 20), rows=100)
        fields = urllib.parse.parse_qs(urllib.parse.urlsplit(get.call_args.args[0]).query)["select"][0]
        self.assertNotIn("language", fields.split(","))


class RecoveryTests(unittest.TestCase):
    def paper(self, doi):
        return MODULE.Paper(
            title='A "BGC-Argo" profile', authors="A. Researcher", journal="Ocean Science",
            published="2026-10-10", published_month="2026-10", published_month_zh="2026-10",
            doi=doi, url="https://doi.org/" + doi, abstract="", group_zh="期刊", group_en="Journal",
            tags="BGC-Argo", summary_zh="摘要：已收录。", summary_en="Abstract: A profile.",
            score=9, rank=1,
        )

    def test_one_bad_record_cannot_block_verified_papers(self):
        candidates = [self.paper("10.1/first"), self.paper("10.1/second")]
        with patch.object(backfill.check, "validate", side_effect=[["mismatch"], []]):
            self.assertEqual(MODULE.verify_candidates("2026-12-29", candidates), candidates[1:])
        with patch.object(backfill.check, "validate", return_value=["unavailable"]):
            with self.assertRaises(RuntimeError):
                MODULE.verify_candidates("2026-12-29", candidates)

    def test_windows_include_every_day_once_and_separate_today(self):
        from datetime import timedelta
        start, end = date(2026, 11, 21), date(2026, 12, 29)
        periods = list(backfill.windows(start, end))
        self.assertEqual(periods[0], (end, end))
        dates = [lo + timedelta(days=i) for lo, hi in periods for i in range((hi - lo).days + 1)]
        self.assertEqual(len(set(dates)), 39)
        self.assertEqual((len(dates), min(dates), max(dates)), (39, start, end))
        for lo, hi in periods:
            for params, _ in backfill.queries(lo, hi):
                self.assertIn(f"from-created-date:{lo},until-created-date:{hi}", params["filter"])

    def test_uses_deposit_date_and_skips_seen_duplicate_and_out_of_range(self):
        start, end = date(2026, 11, 21), date(2026, 11, 22)
        def record(doi, day):
            return {"DOI": doi, "created": {"date-parts": [[2026, 11, day]]}}
        records = [record("10.1/seen", 21), record("10.1/A", 21), record("10.1/a", 21),
                   record("10.1/b", 22), record("10.1/c", 20)]
        with patch.object(backfill, "queries", return_value=[({}, False)]), patch.object(
            MODULE, "crossref_items", return_value=records
        ), patch.object(MODULE, "paper_from_crossref_item",
                        side_effect=lambda item, *a, **k: self.paper(item["DOI"])):
            batches = backfill.discover(start, end, {"10.1/seen"})
        self.assertEqual([p.doi for p in batches[start.isoformat()]], ["10.1/A"])
        self.assertEqual([p.doi for p in batches[end.isoformat()]], ["10.1/b"])
        self.assertEqual(len(batches), 2)

    def test_refresh_preserves_old_papers_and_validates_each_new_one(self):
        today = "2026-12-29"
        with patch.object(MODULE, "previous_italian_uses", return_value={}):
            block = MODULE.issue_block(today, [self.paper("10.1/A")])
            new = [self.paper("10.1/a"), self.paper("10.1/B"), self.paper("10.1/C")]
            with patch.object(backfill.check, "validate", return_value=[]) as validate:
                updated, papers = backfill.build_issue(today, block, new, 2, False)
            self.assertEqual(validate.call_count, 2)
            self.assertEqual([p.doi for p in papers], ["10.1/A", "10.1/B"])
            self.assertEqual(MODULE.saved_papers(updated)[0].summary_zh, "摘要：已收录。")
            self.assertNotIn("retrospective: true", updated)
            self.assertIn("retrospective: true", MODULE.issue_block(today, papers, retrospective=True))
            with patch.object(backfill.check, "validate", return_value=["bad DOI"]):
                with self.assertRaisesRegex(ValueError, "existing paper"):
                    backfill.build_issue(today, block, new, 50, False)

    def test_archive_dates_remain_in_reverse_order(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp, patch.object(MODULE, "DATA_PATH", Path(tmp) / "data.yml"), \
                patch.object(MODULE, "write_docx"), patch.object(MODULE, "update_history"), \
                patch.object(MODULE, "ensure_page"):
            saved = {'2026-12-29': '- date: "2026-12-29"\n', '2026-11-20': '- date: "2026-11-20"\n'}
            updates = {'2026-11-25': ('- date: "2026-11-25"\n', [])}
            backfill.write_issues(saved, updates, '2026-12-29')
            result = VALIDATOR.issue_blocks(MODULE.DATA_PATH.read_text())
            self.assertEqual([d for d, _ in result], ["2026-12-29", "2026-11-25", "2026-11-20"])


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
