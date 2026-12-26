"""Run a deterministic simulation with synthetic reports."""
import argparse
import asyncio
import json
from dataclasses import asdict, replace

from .core import Candidate, Report, Role, Verdict, review


async def run(scenario: str) -> int:
    change = Candidate("example/tickets", "a" * 40, "b" * 40)

    async def sentinel(c: Candidate) -> Report:
        return Report(Role.REVIEW, c, Verdict.PASS, "Review covered the retry path")

    async def chaos(c: Candidate) -> Report:
        if scenario == "block":
            return Report(Role.QA, c, Verdict.BLOCK, "Retry created a second ticket")
        if scenario == "timeout":
            await asyncio.sleep(2)
        return Report(Role.QA, c, Verdict.PASS, "One ticket after two deliveries")

    async def current() -> Candidate:
        return replace(change, head="c" * 40) if scenario == "stale" else change

    decision = await review(
        change, sentinel=sentinel, chaos=chaos, read_refs=current, timeout=0.5
    )
    result = "READY_FOR_HUMAN_REVIEW" if decision.ready_for_human_review else "HOLD"
    print(json.dumps({"simulation": True, "result": result, **asdict(decision)}, indent=2))
    return 0 if decision.ready_for_human_review else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["pass", "block", "stale", "timeout"])
    raise SystemExit(asyncio.run(run(parser.parse_args().scenario)))
