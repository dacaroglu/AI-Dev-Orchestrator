import asyncio
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock

from review_gate import Candidate, Decision, Report, Role, Verdict, review


class GateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.change = Candidate("example/app", "a" * 40, "b" * 40)
        self.code = Report(Role.REVIEW, self.change, Verdict.PASS, "Checked retries")
        self.qa = Report(Role.QA, self.change, Verdict.PASS, "16 tests passed")
        self.sentinel = AsyncMock(return_value=self.code)
        self.chaos = AsyncMock(return_value=self.qa)
        self.refs = AsyncMock(return_value=self.change)

    async def decide(self, timeout=1):
        return await review(self.change, sentinel=self.sentinel, chaos=self.chaos,
                            read_refs=self.refs, timeout=timeout)

    async def test_two_independent_reports_on_same_revision(self):
        result = await self.decide()
        self.assertTrue(result.ready_for_human_review)
        self.assertEqual(result.reports, (self.code, self.qa))
        self.refs.assert_awaited_once_with()

    async def test_reviewers_actually_overlap(self):
        barrier = asyncio.Barrier(2)

        async def arrive(change):
            await barrier.wait()
            return self.code

        async def join(change):
            await barrier.wait()
            return self.qa

        self.sentinel.side_effect = arrive
        self.chaos.side_effect = join
        self.assertTrue((await self.decide()).ready_for_human_review)

    async def test_rejected_or_incomplete(self):
        for verdict in (Verdict.BLOCK, Verdict.INCOMPLETE):
            with self.subTest(verdict=verdict):
                self.chaos.return_value = replace(self.qa, verdict=verdict)
                self.assertFalse((await self.decide()).ready_for_human_review)

    async def test_ref_drift_after_passing_reviews(self):
        for field in ("base", "head", "repository"):
            with self.subTest(field=field):
                v = "other/app" if field == "repository" else "c" * 40
                self.refs.return_value = replace(self.change, **{field: v})
                result = await self.decide()
                self.assertIn("changed", result.reasons[0])

    async def test_replayed_report(self):
        old = replace(self.change, head="d" * 40)
        self.chaos.return_value = replace(self.qa, candidate=old)
        self.assertFalse((await self.decide()).ready_for_human_review)

    async def test_wrong_role_or_malformed_input(self):
        for bad in (None, self.code, replace(self.qa, evidence=" "),
                    replace(self.qa, verdict="pass")):
            with self.subTest(bad=bad):
                self.chaos.return_value = bad
                result = await self.decide()
                self.assertEqual(result.reports[1].verdict, Verdict.INCOMPLETE)
                self.assertFalse(result.ready_for_human_review)

    async def test_provider_failure_keeps_independent_evidence(self):
        self.sentinel.side_effect = ValueError("private-provider-text")
        result = await self.decide()
        self.assertEqual(result.reports[1], self.qa)
        self.assertFalse(result.ready_for_human_review)
        self.assertNotIn("private-provider-text", repr(result))

    async def test_unavailable_ref_reader(self):
        self.refs.side_effect = OSError
        self.assertFalse((await self.decide()).ready_for_human_review)

    async def test_deadline_cancels_waiting_worker(self):
        stopped = asyncio.Event()

        async def hang(change):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.chaos.side_effect = hang
        result = await self.decide(timeout=0.05)
        self.assertIn("deadline", result.reasons[0])
        self.assertTrue(stopped.is_set())

    async def test_caller_cancellation_propagates(self):
        started = asyncio.Event()

        async def hang(change):
            started.set()
            await asyncio.Event().wait()

        self.sentinel.side_effect = hang
        task = asyncio.create_task(self.decide())
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_invalid_timeout(self):
        for value in [0, -1, float("inf"), float("nan")]:
            with self.assertRaises(ValueError):
                await self.decide(timeout=value)

    def test_no_change_or_abbreviated_sha(self):
        for head in (self.change.base, "abcdef", "x" * 40):
            with self.assertRaises(ValueError):
                replace(self.change, head=head)

    def test_missing_or_duplicate_report_cannot_vote_twice(self):
        for reports in ((), (self.code,), (self.qa, self.qa)):
            decision = Decision(self.change, reports, ())
            self.assertFalse(decision.ready_for_human_review)
