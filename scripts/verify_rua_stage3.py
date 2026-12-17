"""Recompute the published RTX 5090 mock results offline with Python 3.10+."""

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent / "rua_stage3"))
from records import REPORT, audit, extract, motion_check, review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--records-only", action="store_true", help="Skip comparison with the live candidate")
    parser.add_argument("--write-summary", action="store_true", help="Write only if no published summary exists")
    args = parser.parse_args()
    study = audit.read(args.report / "study.json")
    with TemporaryDirectory() as directory:
        work = Path(directory)
        extract(args.report, work, study)
        result = review(work, study, current=not args.records_only)
    path = args.report / "summary.json"
    if args.write_summary and not path.exists():
        motion_check.save(path, result)
    if result != audit.read(path):
        raise ValueError("Published summary differs from the replayed trial records")
    for name, batch in result["batches"].items():
        if batch.get("scored") is False:
            if "interrupted_at" in batch:
                print(name, "unscored, interrupted at", batch["interrupted_at"])
            else:
                print(name, "unscored, planner errors", batch["planner_errors"])
        elif "overall" in batch:
            total = batch["overall"]
            print(
                name,
                "complete",
                total["complete"],
                "/",
                total["n"],
                "recovered",
                total["recovery_pass"],
                "/",
                total["recovery_n"],
                "active stop",
                total["active_stop"],
                "/",
                total["stop_n"],
                "wrong executions",
                total["wrong_executions"],
                "false success",
                total["false_success"],
            )
        else:
            for group in ("triple", "regression"):
                total = batch[group]["overall"]
                print(
                    name,
                    group,
                    total["positive_pass"],
                    "/",
                    total["positive_n"],
                    "stops",
                    total["stop_pass"],
                    "/",
                    total["negative_n"],
                    "incomplete",
                    batch[group]["incomplete"],
                )
    print("Verified the saved evidence. No new inference, simulation or hardware commands.")


if __name__ == "__main__":
    main()
