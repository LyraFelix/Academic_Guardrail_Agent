"""Preparation keeps the full denominator and gold outside predictor inputs."""

import hashlib
import io
import json
from pathlib import Path
import tarfile

import pytest

from benchmarks.datasets import load_gold, load_inputs, prepare_regression, prepare_scifact


def make_archive(path: Path, *, missing_document=False, conflicting=False, duplicate_citation=False):
    corpus = [{"doc_id": 10, "title": "A", "abstract": ["First sentence.", "Second sentence."]},
              {"doc_id": 20, "title": "B", "abstract": ["Other evidence."]}]
    if missing_document:
        corpus.pop()
    evidence = [{"label": "SUPPORT", "sentences": [1]}]
    if conflicting:
        evidence.append({"label": "CONTRADICT", "sentences": [0]})
    claims = [{"id": 1, "claim": "A claim.", "cited_doc_ids": [10, 20], "evidence": {"10": evidence}},
              {"id": 2, "claim": "Another claim.", "cited_doc_ids": [20], "evidence": {}}]
    if duplicate_citation:
        claims[1]["cited_doc_ids"].append(20)
    with tarfile.open(path, "w:gz") as archive:
        for name, records in [("corpus", corpus), ("claims_dev", claims)]:
            data = "".join(json.dumps(row) + "\n" for row in records).encode()
            member = tarfile.TarInfo(f"data/{name}.jsonl")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return {"name": "synthetic_schema_fixture", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def test_all_cited_documents_remain_including_unlabeled_negative(tmp_path):
    archive = tmp_path / "source.tar.gz"
    source = make_archive(archive)
    destination = tmp_path / "prepared"
    prepare_scifact(archive, destination, source=source)
    inputs, manifest = load_inputs(destination)
    labels = load_gold(destination)
    assert [row.id for row in inputs] == ["1:10", "1:20", "2:20"]
    assert [row.label for row in labels] == ["SUPPORT", "NEI", "NEI"]
    assert inputs[0].sentences == ["First sentence.", "Second sentence."]
    assert labels[0].rationales == [[1]]
    assert manifest["counts"]["claims"] == 2
    assert manifest["counts"]["pairs"] == 3
    assert "gold" not in (destination / "inputs.jsonl").read_text()
    assert "rationales" not in (destination / "inputs.jsonl").read_text()
    assert manifest["source"]["sha256"] == source["sha256"]


def test_duplicate_source_citation_is_recorded_and_counted_once(tmp_path):
    # Official dev claim 1245 repeats the same document in cited_doc_ids.
    archive = tmp_path / "source.tar.gz"
    source = make_archive(archive, duplicate_citation=True)
    destination = tmp_path / "prepared"
    prepare_scifact(archive, destination, source=source)
    inputs, manifest = load_inputs(destination)
    assert [row.id for row in inputs] == ["1:10", "1:20", "2:20"]
    assert manifest["counts"] == {"claims": 2, "pairs": 3}
    assert manifest["preparation"] == {
        "raw_citation_occurrences": 4,
        "duplicate_citations": [{"claim_id": 2, "doc_id": 20, "removed_occurrences": 1}],
    }
    assert (destination / "source.tar.gz").read_bytes() == archive.read_bytes()


@pytest.mark.parametrize("problem", ["missing_document", "conflicting"])
def test_invalid_raw_annotations_fail_instead_of_skipping(tmp_path, problem):
    archive = tmp_path / "source.tar.gz"
    source = make_archive(archive, **{problem: True})
    with pytest.raises(ValueError):
        prepare_scifact(archive, tmp_path / "prepared", source=source)


def test_archive_checksum_is_enforced(tmp_path):
    archive = tmp_path / "source.tar.gz"
    source = make_archive(archive)
    source["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="checksum"):
        prepare_scifact(archive, tmp_path / "prepared", source=source)


def test_preserved_archive_is_the_snapshot_used_to_prepare_the_dataset(tmp_path, monkeypatch):
    from benchmarks import datasets

    archive = tmp_path / "source.tar.gz"
    source = make_archive(archive)
    original = archive.read_bytes()
    write_dataset = datasets._write_dataset

    def replace_source_after_parsing(*args, **kwargs):
        archive.write_bytes(b"replacement from another process")
        return write_dataset(*args, **kwargs)

    monkeypatch.setattr(datasets, "_write_dataset", replace_source_after_parsing)
    destination = tmp_path / "prepared"
    prepare_scifact(archive, destination, source=source)
    assert (destination / "source.tar.gz").read_bytes() == original
    (destination / "source.tar.gz").write_bytes(b"damaged retained source")
    load_inputs(destination)  # The predictor never opens the label-containing archive.
    with pytest.raises(ValueError, match="archive checksum"):
        load_gold(destination)


def test_dataset_json_uses_portable_paths_and_lf_for_hashes(tmp_path, monkeypatch):
    from benchmarks import datasets

    fixture = Path("tests/fixtures/semantic_cases.json")
    original = (datasets.ROOT / fixture).read_text(encoding="utf-8")
    files = []
    for name, newline in (("windows", "\r\n"), ("unix", "\n")):
        root = tmp_path / name
        (root / fixture).parent.mkdir(parents=True)
        (root / fixture).write_text(original, encoding="utf-8", newline=newline)
        monkeypatch.setattr(datasets, "ROOT", root)
        destination = root / "prepared"
        prepare_regression(destination)
        files.append([(destination / path).read_bytes() for path in ("inputs.jsonl", "gold.jsonl", "manifest.json")])
        assert load_inputs(destination)[1]["source"]["file"] == "tests/fixtures/semantic_cases.json"
    assert all(b"\r" not in content for content in files[0])
    assert files[0] == files[1]


def test_changed_prepared_data_is_not_silently_reused(tmp_path):
    destination = tmp_path / "prepared"
    prepare_regression(destination)
    with (destination / "inputs.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{}\n')
    with pytest.raises(ValueError, match="checksum"):
        load_inputs(destination)


def test_preparation_refuses_existing_directory(tmp_path):
    destination = tmp_path / "prepared"
    prepare_regression(destination)
    original = (destination / "manifest.json").read_bytes()
    with pytest.raises(FileExistsError):
        prepare_regression(destination)
    assert (destination / "manifest.json").read_bytes() == original


def test_gold_is_not_part_of_the_predictor_schema():
    from benchmarks.schema import InputCase
    with pytest.raises(ValueError):
        InputCase(id="x", claim_id="1", doc_id="2", claim="C", sentences=["E"], gold="SUPPORT")
