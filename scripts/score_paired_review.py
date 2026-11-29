"""Score frozen attempts against pinned gold; include every planned case per arm."""

import argparse
import hashlib
import itertools
import json
from pathlib import Path

from benchmarks.client_comparison import ARMS, arm_metrics, paired_metrics, raw_prediction
from benchmarks.datasets import sha256, unique_by_id
from benchmarks.schema import GoldCase
from scripts.codex_review_client import check_isolation


def score(run, gold_path, destination):
    manifest = json.loads((run / "manifest.json").read_bytes())
    if manifest["status"] != "completed":
        raise ValueError("Incomplete comparison; report attempted/remaining work, not a full paired score")
    for filename, digest in manifest["files"].items():
        path = (run / filename).resolve()
        if not path.is_relative_to(run.resolve()) or sha256(path) != digest:
            raise ValueError(f"Run artifact changed: {filename}")
    plan = json.loads((run / "plan.json").read_bytes())
    if sha256(run / "plan.json") != manifest["plan_sha256"]:
        raise ValueError("Run plan checksum mismatch")
    rows = json.loads((run / "rows.json").read_bytes())
    schedule = plan["schedule"]
    case_ids = {item["id"] for item in schedule}
    required = {(identifier, arm) for identifier in case_ids for arm in ARMS}
    if (not required or {(item["id"], item["arm"]) for item in schedule} != required
            or len(required) != len(schedule) or len(rows) != len(schedule)
            or manifest["attempted"] != len(rows) or manifest["planned_decisions"] != len(rows)):
        raise ValueError("Rows do not cover the full frozen schedule")
    receipts = []
    for index, (item, row) in enumerate(zip(schedule, rows)):
        attempt = f"attempt_{index:03d}"
        if (row["id"], row["arm"], row["attempt"]) != (item["id"], item["arm"], attempt):
            raise ValueError("Paired result differs from the scheduled case, arm or attempt")
        name = f"{attempt}/receipt.json"
        if name not in manifest["files"]:
            raise ValueError("Paired result has no pinned model receipt")
        receipt = json.loads((run / name).read_bytes())
        if (receipt.get("requested_model") != plan["model"] or receipt.get("reasoning") != plan["reasoning"]
                or raw_prediction(receipt) != row["prediction"]):
            raise ValueError("Paired result differs from its model receipt or configuration")
        receipts.append(receipt)
    seen_threads = set()
    try:
        for start in range(0, len(receipts), len(ARMS)):
            check_isolation(receipts[start:start + len(ARMS)], seen_threads)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from exc
    raw_gold = gold_path.read_bytes()
    if hashlib.sha256(raw_gold).hexdigest() != plan["expected_gold_sha256"]:
        raise ValueError("Gold differs from snapshot frozen before judging")
    gold = {key: item.label for key, item in unique_by_id([
        GoldCase.model_validate_json(line) for line in raw_gold.decode("utf-8").splitlines() if line.strip()]).items()}
    if set(gold) != case_ids or any(label is None for label in gold.values()):
        raise ValueError("Gold must provide a fact label for every frozen case")
    grouped = {arm: [row for row in rows if row["arm"] == arm] for arm in ARMS}
    result = {"protocol": plan["protocol"], "requested_model": manifest["model"],
              "reasoning": manifest["reasoning"], "cli_version": manifest["cli_version"],
              "run_manifest_sha256": sha256(run / "manifest.json"),
              "gold_sha256": plan["expected_gold_sha256"],
              "arms": {arm: arm_metrics(group, gold) for arm, group in grouped.items()},
              "pairs": {f"{left}_to_{right}": paired_metrics(grouped[left], grouped[right], gold)
                        for left, right in itertools.combinations(ARMS, 2)},
              "cases": [{**row, "gold": gold[row["id"]], "correct": row["prediction"] == gold[row["id"]]} for row in rows],
              "mcp_record_seconds": manifest["mcp_record_seconds"],
              "boundary": "Raw model labels are primary; all arms use the same offline acceptance check; MCP also records over transport. Small public-train exploratory sample, no confirmed generalization or human-time/currency savings."}
    with destination.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = score(args.run, args.gold, args.output)
    print(json.dumps({arm: values["raw_accuracy"] for arm, values in result["arms"].items()}))
