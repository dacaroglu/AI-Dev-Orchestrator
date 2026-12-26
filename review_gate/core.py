"""Async review policy. The caller owns authentication and any Git writes."""
import asyncio
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    REVIEW = "sentinel"
    QA = "chaos"


class Verdict(StrEnum):
    PASS = "pass"
    BLOCK = "block"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class Candidate:
    repository: str
    base: str
    head: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", self.repository, re.ASCII):
            raise ValueError("Expected owner/repository")
        for sha in (self.base, self.head):
            if not re.fullmatch("[a-f0-9]{40}", sha):
                raise ValueError("Expected a full lowercase Git SHA-1")
        if self.base == self.head:
            raise ValueError("No change to review")


@dataclass(frozen=True, slots=True)
class Report:
    role: Role
    candidate: Candidate
    verdict: Verdict
    evidence: str


@dataclass(frozen=True, slots=True)
class Decision:
    candidate: Candidate
    reports: tuple[Report, ...]
    reasons: tuple[str, ...]

    @property
    def ready_for_human_review(self) -> bool:
        return (
            not self.reasons
            and len(self.reports) == 2
            and self.reports[0].role is Role.REVIEW
            and self.reports[1].role is Role.QA
            and all(
                report.verdict is Verdict.PASS
                and report.candidate == self.candidate
                and bool(report.evidence.strip())
                for report in self.reports
            )
        )


Reviewer = Callable[[Candidate], Awaitable[Report]]
ReadRefs = Callable[[], Awaitable[Candidate]]


async def _collect(role: Role, agent: Reviewer, change: Candidate) -> Report:
    def incomplete(reason: str) -> Report:
        return Report(role, change, Verdict.INCOMPLETE, reason)

    try:
        result = await agent(change)
    except TimeoutError:
        return incomplete("deadline exceeded")
    except Exception as exc:
        # Provider error messages can contain private payloads or credentials.
        return incomplete(f"review failed ({type(exc).__name__})")

    if not isinstance(result, Report) or result.role is not role:
        return incomplete("unexpected reviewer")
    if result.candidate != change:
        return incomplete("report belongs to a different revision or repository")
    if not isinstance(result.verdict, Verdict):
        return incomplete("unknown verdict")
    if not isinstance(result.evidence, str) or not result.evidence.strip():
        return incomplete("missing evidence")
    return result


async def review(
    change: Candidate,
    *,
    sentinel: Reviewer,
    chaos: Reviewer,
    read_refs: ReadRefs,
    timeout: float = 30,
) -> Decision:
    """Run two independent checks and re-read the refs before recommending review.

    The timeout covers the entire operation. A failed adapter cannot vote for
    another role. Cancellation by the caller propagates to the child tasks.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be finite and positive")

    reports: tuple[Report, ...] = ()
    try:
        async with asyncio.timeout(timeout):
            async with asyncio.TaskGroup() as group:
                code = group.create_task(_collect(Role.REVIEW, sentinel, change))
                qa = group.create_task(_collect(Role.QA, chaos, change))
            if code.cancelled() or qa.cancelled():
                return Decision(change, (), ("review task cancelled",))
            reports = (code.result(), qa.result())
            reasons = [
                f"{r.role.value}: {r.verdict.value} ({r.evidence})"
                for r in reports if r.verdict is not Verdict.PASS
            ]
            try:
                latest = await read_refs()
            except Exception:
                reasons.append("could not verify the current refs")
            else:
                if latest != change:
                    reasons.append("repository, base or head changed during review")
    except TimeoutError:
        return Decision(change, reports, ("review deadline exceeded",))

    return Decision(change, reports, tuple(reasons))
