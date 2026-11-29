"""Verify mixed citation coverage and historical judgments through the offline MCP server."""

import argparse
import asyncio
from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil

from academic_guardrail.core.text_extraction import read_document
from scripts.client_review_batch import call, server
from scripts.validate_local_followup import complete_packet
from scripts.validate_manuscript_review import EXAMPLES, example_judgment, write_numbered_word


PROTOCOL_PHRASE = "The threshold protocol used 25 samples."
PDF_VERSIONS = EXAMPLES / "revision_refs"
EXPECTED_MARKERS = ["[1]", "[2]", "(Chen et al., 2020)", "(Nguyen, 2018)", "(Lee, 2021)"]


class ReportCards(HTMLParser):
    """Read the filter value and visible or expandable history from each actual report card."""

    def __init__(self):
        super().__init__()
        self.outcomes = {}
        self.contents = {}
        self.active = None

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if "data-occurrence-id" in data:
            self.active = data["data-occurrence-id"]
            self.outcomes[self.active] = data["data-review-outcome"]
            self.contents[self.active] = []

    def handle_endtag(self, tag):
        if tag == "article":
            self.active = None

    def handle_data(self, data):
        if self.active:
            self.contents[self.active].append(data)


def write_draft(draft, text):
    if draft.suffix == ".docx":
        write_numbered_word(text, draft)
    else:
        draft.write_text(text, encoding="utf-8")


def check_queue(queue, draft):
    rows = queue["occurrences"]
    manuscript = read_document(str(draft)).text
    assert queue["total_references"] == 4 and queue["total_occurrences"] == 5
    assert [row["marker"] for row in rows] == EXPECTED_MARKERS, [r["marker"] for r in rows]
    for row in rows:
        location = row["location"]
        assert manuscript[location["char_start"]:location["char_end"]] == row["marker"]
        assert row["marker"] in row["claim"] and Path(location["file_path"]) == draft
    assert [r["citation_id"] for r in rows[:3]] == ["cit_1", "cit_2", "cit_2"]
    assert all(r["state"] == "PENDING" for r in rows[:3])
    for row, reason, candidates in zip(rows[3:], ["NO_MATCH", "AMBIGUOUS"], [[], ["cit_3", "cit_4"]]):
        assert row["state"] == "NEEDS_CONFIRMATION" and row["packet_id"] is None
        assert row["citation_confirmation"]["reason"] == reason
        assert set(row["citation_confirmation"]["candidate_citation_ids"]) == set(candidates)
    return rows


async def record_example(session, log, row):
    first = await call(session, "read_claim_evidence", {"packet_id": row["packet_id"]}, log)
    assert first["packet_sha256"] == row["packet_sha256"]
    packet = await complete_packet(session, first, log)
    if row["citation_id"] == "cit_1":
        units = packet["evidence"]
        unit = next(item for item in units if PROTOCOL_PHRASE in item["text"])
        judgment = {
            "client_model": "Scripted PDF fixture", "conclusion": "SUPPORTED",
            "rationale": "The sample count matches the protocol.",
            "reviewed_evidence_ids": [item["id"] for item in units],
            "quotes": [{"evidence_id": unit["id"], "quote": PROTOCOL_PHRASE}],
            "findings": [{"claim_part": "25 samples", "relation": "SUPPORTS", "evidence_ids": [unit["id"]],
                          "reason": "The protocol reports this sample count."}],
            "checks": {"subject": "Threshold protocol.", "relation": "Sample count.", "numbers": "25.",
                       "scope": "Original PDF.", "counterevidence": "No alternative count in this version."},
        }
    else:
        judgment = example_judgment(row["claim"], packet["evidence"])
    saved = await call(session, "record_claim_review", {
        "packet_id": row["packet_id"], "expected_packet_sha256": row["packet_sha256"], "judgment": judgment}, log)
    source = Path(row["source_path"])
    text = read_document(str(source)).text
    for quote in saved["quotes"]:
        loc = quote["location"]
        assert Path(loc["file_path"]) == source and text[loc["char_start"]:loc["char_end"]] == quote["quote"]
        if source.suffix == ".pdf":
            assert loc["page"] == 1
    return saved


def check_report(report, original_rows, records, historical_ids):
    cards = ReportCards()
    cards.feed(Path(report["output_path"]).read_text(encoding="utf-8"))
    rows = {row["occurrence_id"]: row for row in report["occurrences"]}
    assert set(rows) == set(cards.outcomes) == {row["occurrence_id"] for row in original_rows}
    assert report["historical_count"] == len(historical_ids)
    assert report["reviewed_count"] == len(records) - len(historical_ids)
    counts = Counter()
    for key, saved in records.items():
        row = rows[key]
        verdict = saved["judgment"]["conclusion"]
        if key in historical_ids:
            assert row["state"] == cards.outcomes[key] == "HISTORICAL"
            assert row["review_id"] is None and row["conclusion"] is None
            assert row["historical_review_id"] == saved["review_id"] and row["historical_conclusion"] == verdict
        else:
            assert row["state"] == "REVIEWED" and row["conclusion"] == cards.outcomes[key] == verdict
            assert row["review_id"] == saved["review_id"]
            counts[verdict] += 1
        card = " ".join(cards.contents[key])
        assert saved["review_id"] in row["review_ids"] and all(q["quote"] in card for q in saved["quotes"])
    assert Counter(report["current_conclusion_counts"]) == counts
    if report["manuscript_status"] == "CURRENT":
        assert report["needs_confirmation_count"] == 2
        for row in original_rows[3:]:
            key = row["occurrence_id"]
            assert cards.outcomes[key] == "NEEDS_CONFIRMATION"
            assert row["marker"] in " ".join(cards.contents[key])
    return {"report": report["output_path"], "current": dict(counts), "historical": len(historical_ids),
            "needs_confirmation": report["needs_confirmation_count"], "filter_values": cards.outcomes}


async def verify_draft(output, suffix):
    output.mkdir()
    refs = output / "references"
    refs.mkdir()
    pdf = refs / "protocol.pdf"
    original_pdf = PDF_VERSIONS / "protocol_original.pdf"
    shutil.copyfile(original_pdf, pdf)
    shutil.copyfile(EXAMPLES / "manuscript_refs" / "simclr.txt", refs / "simclr.txt")
    text = (EXAMPLES / "mixed_citation_review.md").read_text(encoding="utf-8")
    draft = output / ("draft." + suffix)
    write_draft(draft, text)
    shutil.copyfile(draft, output / ("original." + suffix))
    results = {}
    with (output / "transcript.jsonl").open("x", encoding="utf-8") as log:
        async with server(output, output) as session:
            queue = await call(session, "prepare_manuscript_review", {
                "file_path": str(draft), "refs_dir": str(refs), "offline": True}, log)
            rows = check_queue(queue, draft)
            records = {}
            for row in rows[:3]:
                records[row["occurrence_id"]] = await record_example(session, log, row)

            async def export(name, historical_ids, expected_draft_status):
                report = await call(session, "generate_manuscript_review_report", {
                    "manuscript_id": queue["manuscript_id"], "output_path": str(output / (name + ".html"))}, log)
                assert report["manuscript_status"] == expected_draft_status
                for row in report["occurrences"]:
                    if row["occurrence_id"] in records:
                        replaced = name == "changed_paper" and row["occurrence_id"] in historical_ids
                        assert row["source_status"] == ("CHANGED" if replaced else "CURRENT")
                results[name] = check_report(report, rows, records, historical_ids)

            await export("initial", set(), "CURRENT")
            shutil.copyfile(PDF_VERSIONS / "protocol_replacement.pdf", pdf)
            new_pdf_text = read_document(str(pdf)).text
            assert "used 40 samples" in new_pdf_text and PROTOCOL_PHRASE not in new_pdf_text
            await export("changed_paper", {rows[0]["occurrence_id"]}, "CURRENT")
            # Restore the original bytes to isolate a draft-only change in the last report.
            shutil.copyfile(original_pdf, pdf)
            write_draft(draft, text.replace("25 samples [1]", "40 samples [1]"))
            await export("changed_draft", set(records), "CHANGED")
    return results


async def validate(output):
    output.mkdir(parents=True, exist_ok=False)
    summary = {"type": "scripted_mixed_citations_and_revisions", "model_calls": 0, "formats": {}}
    for suffix in ("md", "docx"):
        summary["formats"][suffix] = await verify_draft(output / suffix, suffix)
    (output / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output / "validation.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new directory for the six reports and transcripts")
    asyncio.run(validate(parser.parse_args().output.resolve()))
