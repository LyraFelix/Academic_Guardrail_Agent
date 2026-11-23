"""Citation occurrences in mixed manuscripts must be accounted for, including uncertain matches."""

import pytest

from academic_guardrail.core.parser import DocumentParser


def parse(body, bibliography):
    text = f"{body}\n\n## References\n{bibliography}\n"
    result = DocumentParser().parse("mixed.md", source_bytes=text.encode())
    for item in result.occurrences:
        assert text[item.location.char_start:item.location.char_end] == item.marker
    return result


REFERENCES = ("[1] Chen T, Brown P. First study[J]. 2020.\n"
              "[2] Lee, K. (2021). Second study. Journal.")


def test_mixed_formats_bind_the_same_reference_and_keep_each_sentence():
    sentences = ["First finding [1].", "The second finding differs (Chen et al., 2020).",
                 "Lee (2021) describes another cohort.", "Chen and Brown (2020) agree."]
    result = parse("\n\n".join(sentences), REFERENCES)
    assert [c.citation_id for c in result.occurrences] == ["cit_1", "cit_1", "cit_2", "cit_1"]
    assert [c.claim_sentence for c in result.occurrences] == sentences
    assert len({c.occurrence_id for c in result.occurrences}) == 4
    assert all(c.citation_confirmation is None for c in result.occurrences)


def test_group_keeps_matching_ambiguous_and_missing_members_with_their_own_ranges():
    sentence = "We obtained mixed results (Chen et al., 2020; Lee, 2021; Patel, 2019)."
    result = parse(sentence, REFERENCES + "\n[3] Chen J, Zhao M. Other study[J]. 2020.")
    assert len(result.occurrences) == 3
    ambiguous, known, missing = result.occurrences
    assert [c.marker for c in result.occurrences] == ["Chen et al., 2020", "Lee, 2021", "Patel, 2019"]
    assert all(c.claim_sentence == sentence for c in result.occurrences)
    assert known.citation_id == "cit_2" and known.citation_confirmation is None
    assert ambiguous.citation_confirmation.reason == "AMBIGUOUS"
    assert ambiguous.citation_confirmation.candidate_citation_ids == ["cit_1", "cit_3"]
    assert missing.citation_confirmation.reason == "NO_MATCH"
    assert missing.citation_confirmation.candidate_citation_ids == []
    assert len({c.id for c in result.citations if c.parse_status != "MISSING"}) == 3
    assert {d.code for d in result.diagnostics} == {"AUTHOR_YEAR_AMBIGUOUS", "AUTHOR_YEAR_NO_MATCH"}


def test_same_year_suffix_two_explicit_authors_and_doi_do_not_force_an_incorrect_link():
    bibliography = ("[1] Chen T, Brown P. First study[J]. 2020a.\n"
                    "[2] Chen T, Li P. Second study[J]. 2020b.\n"
                    "[3] Green A. Methods from 2020[J]. 2019. doi: 10.1234/2021.report")
    result = parse("A (Chen, 2020a). B (Chen, 2020c). C (Chen & Li, 2020). "
                   "D (Green, 2020). E (Green, 2021).", bibliography)
    rows = result.occurrences
    assert len(rows) == 5
    assert rows[0].citation_id == "cit_1"
    assert rows[2].citation_id == "cit_2"
    assert all(rows[index].citation_confirmation is not None for index in (1, 3, 4))


def test_numeric_missing_and_ambiguous_entries_share_the_confirmation_contract():
    result = parse("We cite both [1,3].", REFERENCES + "\n[1] Other J. Different study. 2023.")
    duplicate, missing = result.occurrences
    assert duplicate.citation_confirmation.reason == "AMBIGUOUS"
    assert missing.citation_confirmation.reason == "NO_MATCH"
    assert {d.code for d in result.diagnostics} == {"DUPLICATE_REFERENCE_KEY", "UNRESOLVED_CITATION"}


def test_ordinary_years_code_and_masked_bibliography_do_not_create_citations():
    body = ("We collected data in 2020 and later (2021). Figure (2020) shows a trend. "
            "Data were collected (in 2020). Prices increased (adjusted for inflation, 2020). "
            "The filing date was (January 5, 2020). Inline `(Chen, 2020)`. A formula $(Lee, 2021)$. "
            "We cite [1].\n\n```text\nPatel (2019) and (Chen, 2020).\n```")
    result = parse(body, REFERENCES)
    assert [c.marker for c in result.occurrences] == ["[1]"]


def test_month_year_dates_do_not_guess_a_citation_but_explicit_surnames_are_accounted_for():
    body = "The first period (May 2020) predates both studies (May, 2020; March, 2018)."
    result = parse(body, "[1] May R. A population model. 2020.")
    assert [c.marker for c in result.occurrences] == ["May, 2020", "March, 2018"]
    assert result.occurrences[0].citation_id == "cit_1"
    assert result.occurrences[1].citation_confirmation.reason == "NO_MATCH"
    empty = parse("The next period (May 2020) follows work by an unknown author (May, 2020).", REFERENCES)
    item, = empty.occurrences
    assert item.marker == "(May, 2020)" and item.citation_confirmation.reason == "NO_MATCH"


def test_author_like_items_beyond_matching_grammar_remain_visible_without_guessing():
    sentence = "Results (Chen, Brown, & Li, 2020) vary (Lee, 2021; K. Lee, 2021)."
    result = parse(sentence + " See (U.S. Department of Education, 2022).", REFERENCES)
    assert [c.marker for c in result.occurrences] == [
        "(Chen, Brown, & Li, 2020)", "Lee, 2021", "K. Lee, 2021", "(U.S. Department of Education, 2022)"]
    assert result.occurrences[1].citation_id == "cit_2"
    for index in (0, 2, 3):
        confirmation = result.occurrences[index].citation_confirmation
        assert confirmation.reason == "UNPARSED"
        assert confirmation.candidate_citation_ids == []


def test_nested_numeric_and_author_year_markers_preserve_later_positions():
    result = parse("The studies agreed (Chen et al., 2020; [2]). Later work differs [1].", REFERENCES)
    assert [c.citation_id for c in result.occurrences] == ["cit_1", "cit_2", "cit_1"]
    assert result.occurrences[-1].claim_sentence == "Later work differs [1]."


def test_stated_authorship_must_be_consistent_with_the_bibliography():
    references = ("[1] Diaz M. First study. 2022.\n"
                  "[2] Liu M, Kim B, Roy A. Second study. 2023.\n"
                  "[3] Li Q, et al. Third study. 2024.")
    result = parse("Results (Diaz et al., 2022; Liu & Kim, 2023; Li et al., 2024).", references)
    assert [c.citation_confirmation.reason for c in result.occurrences[:2]] == ["NO_MATCH", "NO_MATCH"]
    assert result.occurrences[2].citation_id == "cit_3"


@pytest.mark.parametrize("marker", [
    "K. Lee (2021)", "U.S. Department of Education (2021)", "Chen, Brown, and Lee (2021)",
])
def test_unsupported_narrative_names_cannot_bind_just_the_last_word(marker):
    result = parse(f"Previous work differs. {marker} reports a different finding.", REFERENCES)
    row, = result.occurrences
    assert row.marker == marker and row.citation_confirmation.reason == "UNPARSED"
    assert row.claim_sentence == f"{marker} reports a different finding."


@pytest.mark.parametrize(("organization", "last_word"), [
    ("World Bank", "Bank"), ("Science Foundation", "Foundation"), ("National Research Council", "Council"),
])
def test_organization_and_person_sharing_a_word_never_cross_bind(organization, last_word):
    personal = parse(f"{organization} (2020) reported higher output.", f"[1] {last_word} M. Earnings study. 2020.")
    mention, = personal.occurrences
    assert mention.marker == f"{organization} (2020)"
    assert mention.citation_confirmation.reason == "UNPARSED"
    bibliography = f"[1] {organization}. Economic report. 2020.\n[2] Jane Smith. Personal earnings. 2020."
    institutional = parse(f"{last_word} (2020) found an increase. Smith (2020) found a decrease.", bibliography)
    wrong, correct = institutional.occurrences
    assert wrong.citation_confirmation.reason == "NO_MATCH"
    assert correct.citation_id == "cit_2" and correct.citation_confirmation is None


@pytest.mark.parametrize(("marker", "reference"), [
    ("（张三等，2020）", "张三, 李四. 测量结果[J]. 2020."),
    ("(García-López, 2020)", "J. García-López. A study[J]. 2020."),
    ("(van der Meer, 2020)", "J. van der Meer. A study[J]. 2020."),
])
def test_names_and_original_punctuation_are_preserved(marker, reference):
    result = parse(f"Finding {marker}.", f"[1] {reference}")
    item, = result.occurrences
    assert item.citation_id == "cit_1" and item.marker == marker


def test_post_sentence_group_keeps_previous_claim_and_narrative_opens_its_own_claim():
    result = parse("First result. (Chen, 2020; Lee, 2021) Chen et al. (2020) report a different result.",
                   REFERENCES)
    first, second, third = result.occurrences
    assert first.claim_sentence == second.claim_sentence == "First result. (Chen, 2020; Lee, 2021)"
    assert third.claim_sentence == "Chen et al. (2020) report a different result."
