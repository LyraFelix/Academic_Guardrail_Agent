import re

from scripts.build_pages_demo import build
from scripts.validate_manuscript_review import EXAMPLES, SETTING, TRAINING, example_judgment


def test_public_example_attributes_the_contradicted_batch_and_supported_duration_separately():
    claim = "SimCLR uses a default batch size of 256 for 100 epochs [1]."
    evidence = [{"id": "e1", "text": SETTING}, {"id": "e2", "text": TRAINING}]
    judgment = example_judgment(claim, evidence)
    parts = {item["claim_part"]: item for item in judgment.get("findings", [])}
    assert set(parts) == {"default batch size of 256", "100 epochs"}
    assert parts["default batch size of 256"]["relation"] == "CONTRADICTS"
    assert parts["100 epochs"]["relation"] == "SUPPORTS"
    assert all("e2" in item["evidence_ids"] for item in parts.values())


def test_pages_demo_links_to_the_same_excerpt_it_reviewed(tmp_path):
    output = tmp_path / "public" / "index.html"
    build(output)
    report = output.read_text(encoding="utf-8")
    hrefs = re.findall(r"<a class='source-link' href='([^']+)'", report)
    assert hrefs and set(hrefs) == {"references/simclr.txt"}
    assert "file://" not in report.casefold()
    assert (output.parent / hrefs[0]).read_bytes() == (EXAMPLES / "manuscript_refs/simclr.txt").read_bytes()
