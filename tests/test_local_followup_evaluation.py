"""Offline protocol tests: real storage/retrieval, fake transport and model receipts."""

from contextlib import asynccontextmanager
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest


def modules():
    return tuple(importlib.import_module(name) for name in (
        "benchmarks.local_followup_evaluation", "scripts.prepare_local_followup_evaluation",
        "scripts.run_local_followup_evaluation", "scripts.score_local_followup_evaluation"))


@pytest.fixture
def material(tmp_path):
    return make_material(tmp_path)


def make_material(tmp_path, *, identifier="dev_001", partition="dev", paper_id="synthetic",
                  fulltext_label="SUPPORTED"):
    refs = tmp_path / "refs"
    refs.mkdir()
    source = refs / "study.txt"
    fixture = Path(__file__).resolve().parents[1] / "docs/examples/local_followup_refs/study.txt"
    shutil.copyfile(fixture, source)
    observations = "\n\n".join(f"Additional observation {index} discusses study limitations." for index in range(40))
    source.write_text(source.read_text(encoding="utf-8").replace("\nReferences\n", f"\n{observations}\n\nReferences\n"),
                      encoding="utf-8")
    item = {"id": identifier, "partition": partition, "paper_id": paper_id,
            "claim": "The treatment reduced mortality by 25% at six months.",
            "citation_str_or_doi": "Synthetic Local Follow-up Study",
            "paper_title": "Synthetic Local Follow-up Study", "source_path": str(source)}
    inputs = tmp_path / "inputs.jsonl"
    inputs.write_text(json.dumps(item) + "\n", encoding="utf-8")
    gold_bytes = (json.dumps({"id": item["id"], "fulltext_label": fulltext_label,
                              "abstract_only_label": "NOT_ENOUGH_EVIDENCE"}) + "\n").encode()
    gold = tmp_path / "gold.jsonl"
    gold.write_bytes(gold_bytes)
    return {"inputs": inputs, "refs": refs, "source": source, "gold": gold,
            "gold_hash": hashlib.sha256(gold_bytes).hexdigest(), "root": tmp_path}


def install_local_transport(monkeypatch, prep, runner):
    """Only replace the wire; exercise production preparation, lookup and records."""
    from academic_guardrail.core.claim_review import evidence_page, packet_response
    from academic_guardrail.core.followup_report import save_review_report
    from academic_guardrail.core.local_review import follow_up_review, prepare_local_review
    from academic_guardrail.core.review_models import ClientJudgment
    from academic_guardrail.core.review_store import ReviewStore, content_digest

    @asynccontextmanager
    async def server(batch, output):
        yield ReviewStore(batch / "stored")
        (output / "boundary_attempts.json").write_text("[]", encoding="utf-8")

    async def call(store, name, arguments, log):
        if name == "prepare_local_claim_review":
            packet = await prepare_local_review(**arguments, store=store)
            result = {**packet_response(packet, content_digest(packet.model_dump(mode="json"))),
                      "local_review": store.load_context(packet.packet_id).model_dump(mode="json")}
        elif name == "read_claim_evidence":
            packet = store.load_packet(arguments["packet_id"])
            result = {**evidence_page(packet, arguments["offset"]),
                      "packet_sha256": content_digest(packet.model_dump(mode="json"))}
        elif name == "record_claim_review":
            result = store.record(arguments["packet_id"], ClientJudgment.model_validate(arguments["judgment"]),
                                  arguments["expected_packet_sha256"])
        elif name == "follow_up_local_claim":
            packet = follow_up_review(**arguments, store=store)
            result = {**packet_response(packet, content_digest(packet.model_dump(mode="json"))),
                      "local_review": store.load_context(packet.packet_id).model_dump(mode="json")}
        elif name == "generate_claim_review_report":
            result = save_review_report(store, **arguments)
        else:
            raise AssertionError(name)
        log.write(json.dumps({"tool": name, "arguments": arguments, "response": result}) + "\n")
        log.flush()
        return result

    for module in (prep, runner):
        monkeypatch.setattr(module, "server", server)
        monkeypatch.setattr(module, "call", call)
    monkeypatch.setattr(importlib.import_module("scripts.validate_local_followup"), "call", call)
    monkeypatch.setattr(runner, "cli_version", lambda: "offline fixture")


def fake_model(monkeypatch, runner, decisions, *, missing_usage=False, thread_namespace=""):
    """Return immutable raw responses whose semantics are controlled by each test."""
    calls = []

    def invoke(prompt, schema, destination, timeout):
        from scripts.codex_review_client import MODEL, REASONING
        from scripts.validate_local_followup import fixture_judgment
        destination.mkdir(parents=True)
        data = json.loads(prompt.split("SOURCE_DATA_JSON\n", 1)[1].split("\n\nPRIOR_JUDGMENT_JSON", 1)[0])
        stage = destination.name.split("_", 2)[-1]
        choice = decisions.get(stage, "SUPPORTED")
        response = fixture_judgment(data, final=choice not in {"NEI", "NO_GAP", "BAD_GAP", "TOOLS", "DECISIVE", "NON_OBJECT"})
        response["client_model"] = MODEL
        response.update(suggested_revision=None, findings=[])
        if choice == "CONTRADICTED":
            response["conclusion"] = "CONTRADICTED"
        if choice == "DECISIVE":
            response.update(conclusion="SUPPORTED", missing_evidence=[],
                            quotes=[{"evidence_id": data["evidence"][0]["id"], "quote": data["evidence"][0]["text"]}])
        if choice == "BAD_QUOTE":
            response["quotes"][0]["quote"] = "not an exact source quotation"
        if choice == "NO_GAP":
            response["missing_evidence"] = []
        if choice == "BAD_GAP":
            response["missing_evidence"][0]["claim_part"] = "absent claim substring"
        if choice == "NON_OBJECT":
            response = ["valid JSON, invalid judgment shape"]
        receipt = {"requested_model": MODEL, "reasoning": REASONING, "elapsed_seconds": 0.5,
                   "returncode": 0, "error": None, "event_stream_valid": True, "response": response,
                   "thread_ids": [f"thread-{thread_namespace}{destination.name}"], "completed_turns": 1,
                   "tool_items": [], "failed_turns": 0, "warnings": [],
                   "usage": None if missing_usage else {"input_tokens": 100, "cached_input_tokens": 0,
                                                         "output_tokens": 20}}
        if choice == "FAIL":
            receipt.update(error="cli_or_turn_failure", response=None)
        if choice == "TOOLS":
            receipt.update(error="cli_or_turn_failure", tool_items=["command_execution"])
        if choice == "DUPLICATE_THREAD":
            receipt["thread_ids"] = [f"thread-{thread_namespace}attempt_000_initial"]
        calls.append((stage, receipt))
        for name, value in (("receipt.json", receipt), ("response.json", response),
                            ("command.json", ["fake-model-no-external-call"])):
            (destination / name).write_text(json.dumps(value), encoding="utf-8")
        (destination / "events.jsonl").write_text("{}\n", encoding="utf-8")
        (destination / "stderr.txt").write_text("", encoding="utf-8")
        (destination / "prompt.txt").write_bytes(prompt.encode("utf-8"))
        return receipt

    monkeypatch.setattr(runner, "invoke", invoke)
    return calls


async def freeze(material, prep):
    output = material["root"] / "prepared"
    await prep.prepare(material["inputs"], material["refs"], output, material["gold_hash"])
    return output / "plan.json"


@pytest.mark.asyncio
async def test_prepare_reads_all_pages_and_never_opens_gold(material, monkeypatch):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    original_open = Path.open

    def no_gold(path, *args, **kwargs):
        assert path.resolve() != material["gold"].resolve(), "gold was opened before scoring"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", no_gold)
    plan_path = await freeze(material, prep)
    plan, _, _ = helper.load_plan(plan_path)
    case = plan["cases"][0]
    full = helper.load_packet_view(plan_path.parent, case["full_text_packet"])
    assert len(full["evidence"]) > 24
    assert len(full["evidence"]) == full["total_evidence"]
    assert full["local_review"]["source"]["path"] == str(material["source"].resolve())
    assert not list(plan_path.parent.glob("*gold*"))


@pytest.mark.asyncio
async def test_packet_view_cannot_change_the_claim_given_to_the_model(material, monkeypatch):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan_path = await freeze(material, prep)
    plan, _, _ = helper.load_plan(plan_path)
    case = plan["cases"][0]
    packet = helper.load_packet_view(plan_path.parent, case["abstract_packet"])
    packet["claim"] = "A substituted question is not the frozen claim."
    with pytest.raises(ValueError, match="claim"):
        helper.check_packet(plan_path.parent, packet, case["input"], "abstract")


@pytest.mark.asyncio
async def test_case_identifier_cannot_differ_from_its_frozen_input(material, monkeypatch):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    path = await freeze(material, prep)
    plan = json.loads(path.read_bytes())
    plan["cases"][0]["id"] = "different_gold_identifier"
    path.write_text(json.dumps(plan), encoding="utf-8")
    manifest = json.loads((path.parent / "manifest.json").read_bytes())
    manifest["files"] = helper.file_hashes(path.parent)
    (path.parent / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="ID|identifier"):
        helper.load_plan(path)


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["source", "plan", "schema", "code"])
async def test_changed_freeze_prevents_any_model_call(material, monkeypatch, changed):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    if changed == "code":
        monkeypatch.setattr(helper, "runtime_code_hashes", lambda: {"changed": "0" * 64})
    else:
        path = material["source"] if changed == "source" else plan if changed == "plan" else plan.parent / "schema.json"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(" ")
    with pytest.raises(ValueError, match="changed|differs|checksum"):
        await runner.run_async(plan, material["root"] / "run")
    assert calls == []


@pytest.mark.asyncio
async def test_full_workflow_preserves_prepared_store_and_accounts_shared_cost(material, monkeypatch):
    helper, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    before = helper.file_hashes(plan.parent)
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    raw_invoke = runner.invoke
    final_group = threading.Barrier(3)

    def concurrent_finals(prompt, schema, destination, timeout):
        if not destination.name.endswith("_initial"):
            final_group.wait(timeout=10)
        return raw_invoke(prompt, schema, destination, timeout)

    monkeypatch.setattr(runner, "invoke", concurrent_finals)
    run = material["root"] / "run"
    original_open = Path.open
    with monkeypatch.context() as guard:
        def no_gold(path, *args, **kwargs):
            assert path.resolve() != material["gold"].resolve(), "runner opened gold"
            return original_open(path, *args, **kwargs)
        guard.setattr(Path, "open", no_gold)
        manifest = await runner.run_async(plan, run)
    assert manifest["status"] == "completed"
    assert manifest["actual_cli_calls"] == len(calls) == 4
    assert manifest["max_parallel"] == 3
    assert helper.file_hashes(plan.parent) == before
    frozen = json.loads(plan.read_bytes())
    source = helper.load_packet_view(plan.parent, frozen["cases"][0]["abstract_packet"])["local_review"]["source"]
    identity = {key: source[key] for key in ("title", "doi")}
    for line in (run / "requests.jsonl").read_text().splitlines():
        request = json.loads(line)
        assert (run / request["prompt_file"]).read_bytes() == (run / request["attempt"] / "prompt.txt").read_bytes()
        prompt = (run / request["prompt_file"]).read_text(encoding="utf-8")
        payload = json.loads(prompt.split("SOURCE_DATA_JSON\n", 1)[1].split("\n\nPRIOR_JUDGMENT_JSON", 1)[0])
        assert payload["source_identity"] == identity
    report = scorer.score(run, material["gold"], material["root"] / "score.json")
    assert report["actual_cost"]["model_calls"] == 4
    assert report["arms"]["fulltext_single"]["cost"]["model_calls"] == 1
    assert report["arms"]["local_followup"]["cost"]["model_calls"] == 2
    assert report["arms"]["fulltext_direct"]["cost"]["model_calls"] == 2
    assert report["arms"]["local_followup"]["correct_concrete"]["count"] == 1
    assert report["retrieval"]["requested"] == 1
    assert report["paired_primary"]["left"] == "fulltext_single"
    assert report["paired_secondary"]["left"] == "fulltext_direct"
    assert (run / "review_report.html").exists()


@pytest.mark.asyncio
async def test_decisive_initial_is_carried_forward_but_direct_still_runs(material, monkeypatch):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, {"initial": "DECISIVE", "fulltext_direct": "CONTRADICTED"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    result = scorer.score(run, material["gold"], material["root"] / "score.json")
    assert len(calls) == result["actual_cost"]["model_calls"] == 3
    assert result["arms"]["local_followup"]["cost"]["model_calls"] == 1
    assert result["arms"]["fulltext_direct"]["cost"]["model_calls"] == 2
    assert result["retrieval"]["requested"] == 0
    assert result["arms"]["fulltext_direct"]["false_concrete"]["count"] == 1
    assert result["paired_secondary"]["correct_concrete"]["right_wins"] == ["dev_001"]


@pytest.mark.asyncio
@pytest.mark.parametrize("initial,prediction", [("NO_GAP", "NEI"), ("BAD_GAP", "NEI"), ("NON_OBJECT", "ERROR")])
async def test_invalid_or_missing_initial_data_stays_in_denominator(material, monkeypatch, initial, prediction):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, {"initial": initial})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    result = scorer.score(run, material["gold"], material["root"] / "score.json")
    arm = result["arms"]["local_followup"]
    assert arm["metrics"]["total"] == 1
    assert arm["metrics"]["confusion"]["SUPPORT"][prediction] == 1
    assert arm["workflow_error_cases"] == 1
    assert arm["cost"]["model_calls"] == 1
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_rejected_second_label_remains_raw_and_unknown_usage_is_not_zero(material, monkeypatch):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    fake_model(monkeypatch, runner, {"initial": "NEI", "local_followup": "BAD_QUOTE"}, missing_usage=True)
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    result = scorer.score(run, material["gold"], material["root"] / "score.json")
    arm = result["arms"]["local_followup"]
    assert arm["metrics"]["confusion"]["SUPPORT"]["SUPPORT"] == 1
    assert arm["metrics"]["rejected"] == 1
    assert arm["record_accepted_cases"] == 0
    assert arm["cost"]["reported_tokens"]["input_tokens"] is None
    assert result["actual_cost"]["partial_token_subtotals"]["input_tokens"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [{"initial": "TOOLS"},
                                  {"initial": "NEI", "fulltext_single": "FAIL", "fulltext_direct": "FAIL", "local_followup": "FAIL"},
                                  {"initial": "NEI", "fulltext_direct": "DUPLICATE_THREAD"}])
async def test_isolation_or_all_failed_group_stops_and_cannot_score(material, monkeypatch, second):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, second)
    run = material["root"] / "run"
    with pytest.raises(RuntimeError):
        await runner.run_async(plan, run)
    assert len(calls) <= 4
    if second["initial"] == "TOOLS":
        assert len(calls) == 1
    manifest = json.loads((run / "manifest.json").read_text())
    assert manifest["status"] == "incomplete"
    with pytest.raises(ValueError, match="Incomplete"):
        scorer.score(run, material["gold"], material["root"] / "score.json")


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_stage", ["fulltext_single", "fulltext_direct", "local_followup"])
async def test_one_failed_second_attempt_is_a_completed_denominator_case(material, monkeypatch, failed_stage):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    fake_model(monkeypatch, runner, {"initial": "NEI", failed_stage: "FAIL"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    result = scorer.score(run, material["gold"], material["root"] / "score.json")
    assert result["arms"][failed_stage]["metrics"]["errors"] == 1
    assert result["arms"][failed_stage]["metrics"]["total"] == 1
    assert result["actual_cost"]["model_calls"] == 4


@pytest.mark.asyncio
async def test_failed_lookup_carries_initial_without_ignoring_cost(material, monkeypatch):
    _, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    raw_call = runner.call

    async def fail_lookup(session, name, arguments, log):
        if name == "follow_up_local_claim":
            raise OSError("Synthetic lookup unavailable")
        return await raw_call(session, name, arguments, log)

    monkeypatch.setattr(runner, "call", fail_lookup)
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    result = scorer.score(run, material["gold"], material["root"] / "score.json")
    assert len(calls) == result["actual_cost"]["model_calls"] == 3
    assert {stage for stage, _ in calls} == {"initial", "fulltext_single", "fulltext_direct"}
    local = result["arms"]["local_followup"]
    assert local["outcome_rates"]["NEI"]["count"] == local["metrics"]["total"] == 1
    assert local["cost"]["model_calls"] == 1
    assert local["workflow_error_cases"] == 1
    assert result["retrieval"]["status_counts"] == {"FAILED": 1}


@pytest.mark.asyncio
async def test_scorer_rejects_changed_or_duplicate_results_before_opening_gold(material, monkeypatch):
    helper, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    fake_model(monkeypatch, runner, {"initial": "NEI"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    rows = json.loads((run / "rows.json").read_text())
    (run / "rows.json").write_text(json.dumps(rows + [rows[0]]))
    with pytest.raises(ValueError, match="changed|checksum"):
        scorer.score(run, material["gold"], material["root"] / "score.json")
    manifest = json.loads((run / "manifest.json").read_text())
    manifest["files"] = helper.file_hashes(run)
    (run / "manifest.json").write_text(json.dumps(manifest))
    original_open = Path.open

    def no_gold(path, *args, **kwargs):
        assert path.resolve() != material["gold"].resolve(), "invalid results opened gold"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", no_gold)
    with pytest.raises(ValueError, match="exactly|duplicate|cover"):
        scorer.score(run, material["gold"], material["root"] / "score.json")


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["request", "prompt", "single_prompt", "source_identity"])
async def test_scorer_rechecks_request_and_rendered_prompt_before_gold(material, monkeypatch, tamper):
    helper, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    fake_model(monkeypatch, runner, {"initial": "NEI"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    requests = [json.loads(line) for line in (run / "requests.jsonl").read_text().splitlines()]
    if tamper == "request":
        requests[0]["stage"] = "unrecorded_stage"
    else:
        attempts = [json.loads(line) for line in (run / "attempts.jsonl").read_text().splitlines()]
        stage = "fulltext_single" if tamper in {"single_prompt", "source_identity"} else "fulltext_direct"
        target = next(row for row in attempts if row["stage"] == stage)
        altered = b"An altered prompt must never be silently scored."
        if tamper == "source_identity":
            prompt = (run / target["prompt_file"]).read_text(encoding="utf-8")
            prefix, data = prompt.split("SOURCE_DATA_JSON\n", 1)
            payload = json.loads(data)
            payload["source_identity"]["title"] = "A substituted paper"
            altered = (prefix + "SOURCE_DATA_JSON\n" + json.dumps(payload, ensure_ascii=False)).encode("utf-8")
        (run / target["prompt_file"]).write_bytes(altered)
        (run / target["attempt"] / "prompt.txt").write_bytes(altered)
        target["prompt_sha256"] = hashlib.sha256(altered).hexdigest()
        next(row for row in requests if row["attempt"] == target["attempt"])["prompt_sha256"] = target["prompt_sha256"]
        (run / "attempts.jsonl").write_text("\n".join(json.dumps(row) for row in attempts) + "\n")
    (run / "requests.jsonl").write_text("\n".join(json.dumps(row) for row in requests) + "\n")
    manifest = json.loads((run / "manifest.json").read_bytes())
    manifest["files"] = helper.file_hashes(run)
    (run / "manifest.json").write_text(json.dumps(manifest))
    original_open = Path.open
    def no_gold(path, *args, **kwargs):
        assert path.resolve() != material["gold"].resolve(), "inconsistent run opened gold"
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", no_gold)
    with pytest.raises(ValueError, match="[Pp]rompt|[Rr]equest"):
        scorer.score(run, material["gold"], material["root"] / "score.json")


def test_single_fulltext_is_independent_and_model_identity_is_shared():
    from benchmarks.client_comparison import OUTPUT_INSTRUCTIONS
    from scripts.codex_review_client import MODEL, REASONING, command_for
    helper, _, _, _ = modules()
    packet = {"claim": "An original claim", "evidence": [{"id": "e1", "text": "Complete text"}],
              "local_review": {"source": {"title": "Synthetic paper", "doi": None}}}
    prompt = helper.single_prompt(packet)
    assert "PRIOR_JUDGMENT" not in prompt
    assert "previous judgment" not in prompt.lower()
    assert "Complete text" in prompt
    assert MODEL == "gpt-6.1-terra" and REASONING == "max"
    assert f"client_model to {MODEL}." in OUTPUT_INSTRUCTIONS
    command = command_for("codex", "schema.json", "response.json")
    assert command[command.index("--model") + 1] == MODEL
    assert 'model_reasoning_effort="max"' in command
    assert "multi_agent_v2" in command


def test_all_local_prompt_forms_include_only_the_same_pinned_source_identity():
    helper, _, _, _ = modules()
    identity = {"title": "RoBERTa: Synthetic identity fixture", "doi": "10.0000/synthetic.roberta"}
    abstract = {"claim": "RoBERTa reports that the baseline was undertrained.",
                "evidence": [{"id": "e1", "text": "We report that the baseline was undertrained."}],
                "local_review": {"source": {**identity, "path": "secret-source-path", "sha256": "secret-source-hash"},
                                 "retrieval_status": "secret-retrieval-status"},
                "rule_summary": "secret-rule-hint", "confidence": "secret-confidence"}
    assert "RoBERTa" not in abstract["evidence"][0]["text"]
    full = {**abstract, "evidence": abstract["evidence"] + [{"id": "e2", "text": "Additional body evidence."}]}
    followup = {**abstract, "evidence": full["evidence"],
                "local_review": {**abstract["local_review"], "round": 1}}
    prior = {"rationale": "prior-only-sentinel"}
    prompts = [helper.first_prompt(abstract), helper.single_prompt(full),
               helper.second_prompt(full, prior), helper.second_prompt(followup, prior)]
    for index, prompt in enumerate(prompts):
        payload = json.loads(prompt.split("SOURCE_DATA_JSON\n", 1)[1].split("\n\nPRIOR_JUDGMENT_JSON", 1)[0])
        assert set(payload) == {"claim", "evidence", "source_identity"}
        assert payload["source_identity"] == identity
        assert "secret-" not in prompt
        assert ("prior-only-sentinel" in prompt) == (index >= 2)
        assert ("PRIOR_JUDGMENT_JSON" in prompt) == (index >= 2)
        assert "not as proof" in prompt


@pytest.mark.asyncio
async def test_v2_protocol_is_rejected_after_source_identity_change(material, monkeypatch):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan_path = await freeze(material, prep)
    plan = json.loads(plan_path.read_bytes())
    plan["protocol"] = "local_evidence_followup_v2"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    manifest_path = plan_path.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["files"] = helper.file_hashes(plan_path.parent)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    with pytest.raises(ValueError, match="protocol"):
        await runner.run_async(plan_path, material["root"] / "run")
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["single_cost", "missing_single", "model", "reasoning", "budget"])
async def test_new_stage_integrity_is_checked_before_gold(material, monkeypatch, tamper):
    helper, prep, runner, scorer = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    fake_model(monkeypatch, runner, {"initial": "NEI"})
    run = material["root"] / "run"
    await runner.run_async(plan, run)
    rows = json.loads((run / "rows.json").read_bytes())
    single = next(row for row in rows if row["arm"] == "fulltext_single")
    manifest = json.loads((run / "manifest.json").read_bytes())
    if tamper == "single_cost":
        initial = next(row for row in rows if row["arm"] == "abstract_only")
        single["cost_attempts"].insert(0, initial["attempt"])
    elif tamper == "missing_single":
        rows.remove(single)
    elif tamper in {"model", "reasoning"}:
        receipt_path = run / single["attempt"] / "observed_receipt.json"
        receipt = json.loads(receipt_path.read_bytes())
        receipt["requested_model" if tamper == "model" else "reasoning"] = "changed"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    else:
        manifest["max_actual_cli_calls"] += 1
    (run / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    manifest["files"] = helper.file_hashes(run)
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    original_open = Path.open

    def no_gold(path, *args, **kwargs):
        assert path.resolve() != material["gold"].resolve(), "inconsistent run opened gold"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", no_gold)
    with pytest.raises(ValueError):
        scorer.score(run, material["gold"], material["root"] / "score.json")


def test_token_breakdown_requires_complete_usage_and_does_not_add_reasoning_twice():
    helper, _, _, _ = modules()
    known = {"elapsed_seconds": 1, "usage": {"input_tokens": 100, "cached_input_tokens": 25,
                                            "output_tokens": 20, "reasoning_output_tokens": 10}}
    cost = helper.cost_summary([known, known])
    assert cost["reported_tokens"]["uncached_input_tokens"] == 150
    assert cost["reported_tokens"]["output_tokens"] == 40
    assert cost["reported_tokens"]["reasoning_output_tokens"] == 20
    unknown = {"elapsed_seconds": 1, "usage": {"input_tokens": 30, "output_tokens": 5}}
    partial = helper.cost_summary([known, unknown])
    assert partial["reported_tokens"]["input_tokens"] == 130
    assert partial["reported_tokens"]["cached_input_tokens"] is None
    assert partial["reported_tokens"]["uncached_input_tokens"] is None
    assert partial["reported_tokens"]["reasoning_output_tokens"] is None


@pytest.mark.asyncio
async def test_shared_thread_set_stops_reuse_before_more_calls(material, monkeypatch):
    _, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    study_threads = set()
    await runner.run_async(plan, material["root"] / "run_first", seen_threads=study_threads)
    assert len(study_threads) == len(calls) == 4
    with pytest.raises(RuntimeError, match="thread reused"):
        await runner.run_async(plan, material["root"] / "run_second", seen_threads=study_threads)
    assert len(calls) == 5  # Only the duplicated initial call ran in the next batch.
    manifest = json.loads((material["root"] / "run_second" / "manifest.json").read_bytes())
    assert manifest["status"] == "incomplete" and manifest["actual_cli_calls"] == 1


def copied_core(tmp_path, monkeypatch):
    import academic_guardrail
    helper, _, _, _ = modules()
    source = Path(helper.__file__).resolve().parents[1] / "src" / "academic_guardrail"
    imported = tmp_path / "installed_core"
    for path in source.rglob("*.py"):
        destination = imported / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    monkeypatch.setattr(academic_guardrail, "__file__", str(imported / "__init__.py"))
    return imported


def test_matching_imported_core_allows_different_line_endings(tmp_path, monkeypatch):
    helper, _, _, _ = modules()
    imported = copied_core(tmp_path, monkeypatch)
    for path in imported.rglob("*.py"):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    record = helper.verify_imported_core()
    assert record["matches_checkout"] is True
    assert record["path"] == str(imported.resolve())
    assert "core/ref_store.py" in record["normalized_sha256"]
    assert helper.runtime_code_hashes()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["content", "missing", "extra"])
async def test_stale_imported_core_blocks_prepare_and_run(material, monkeypatch, change):
    helper, prep, runner, _ = modules()
    install_local_transport(monkeypatch, prep, runner)
    plan = await freeze(material, prep)
    calls = fake_model(monkeypatch, runner, {"initial": "NEI"})
    imported = copied_core(material["root"], monkeypatch)
    target = imported / "core" / "ref_store.py"
    if change == "content":
        target.write_bytes(target.read_bytes() + b"\n# An old installed implementation.\n")
    elif change == "missing":
        target.unlink()
    else:
        (imported / "unexpected_module.py").write_text("pass\n", encoding="utf-8")
    new_prepared = material["root"] / "stale_prepared"
    with pytest.raises(ValueError, match="[Ii]mported core"):
        await prep.prepare(material["inputs"], material["refs"], new_prepared, material["gold_hash"])
    with pytest.raises(ValueError, match="[Ii]mported core"):
        await runner.run_async(plan, material["root"] / "stale_run")
    assert calls == [] and not new_prepared.exists()


@pytest.mark.asyncio
async def test_mcp_child_imports_verified_parent_core_before_inherited_pythonpath(tmp_path, monkeypatch):
    import academic_guardrail
    client = importlib.import_module("scripts.client_review_batch")
    shadow = tmp_path / "shadow" / "academic_guardrail"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("# A competing stale installed package.\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(shadow.parent))
    expected = Path(academic_guardrail.__file__).resolve().parent

    class StopBeforeMCP(Exception):
        pass

    @asynccontextmanager
    async def inspect_child(params):
        # Use the real subprocess import mechanism, with the wrapper's exact env.
        result = subprocess.run([sys.executable, "-c",
                                 "import academic_guardrail; print(academic_guardrail.__file__)"],
                                env=params.env, cwd=tmp_path, text=True, capture_output=True, check=True)
        assert Path(result.stdout.strip()).resolve().parent == expected
        raise StopBeforeMCP
        yield  # pragma: no cover

    monkeypatch.setattr(client, "stdio_client", inspect_child)
    with pytest.raises(StopBeforeMCP):
        async with client.server(tmp_path, tmp_path):
            pytest.fail("The import probe should stop before starting an MCP session")
