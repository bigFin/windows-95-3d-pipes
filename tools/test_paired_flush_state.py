#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for tools/paired_flush_state.py.

All input is synthetic text: stamped lines in the shape Wine prints with
``+timestamp,+opengl,+wso_state``. Records come from
``patch_wine_state_observer.sample_record``, so they are byte-for-byte what the
injected observer would emit for that ``seq``. Nothing reads ``out/``, runs
Wine, or touches the host.

What is proven here, one test per invariant (the module docstring numbers
them): every retained line is stamped (1); a flush is recognised only as the
exact ``glFlush`` message on the openGL channel and repeated flushes from two
threads pair independently (2); a ``wso_state`` line must carry one parseable
``WSO`` record and other messages are refused (3); a record on a thread with no
waiting flush, while another thread waits, is refused as ``wrong-thread`` (4);
sequence numbers run 1, 2, 3, ... across threads (5); a second flush before the
first's record is refused (6); ``left`` must equal ``BUDGET - seq`` (7); a
record with no waiting flush is refused (8); a flush still waiting at a clean
end without the budget being spent is ``truncated``, and any final line without
a terminator is ``truncated-line`` (9); flushes after ``left=0``/``seq=BUDGET``
legal on any thread carry no state, and a record after that is refused (10).
The command line maps those outcomes to exit 0, 1 and 2.

Run with:

    python3 tools/test_paired_flush_state.py -v
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import paired_flush_state as pfs
import patch_wine_state_observer as gen

TID = "0044"
OTHER = "004c"
TIME = "660143.104"


def flush(tid: str = TID, stamp: str = TIME) -> str:
    return f"{stamp}:{tid}:trace:opengl:glFlush\n"


def record(seq: int, tid: str = TID, stamp: str = TIME) -> str:
    return f"{stamp}:{tid}:trace:wso_state:observer_on_flush {gen.sample_record(seq=seq)}\n"


def opengl(message: str, tid: str = TID, stamp: str = TIME) -> str:
    return f"{stamp}:{tid}:trace:opengl:{message}\n"


def paired(seq: int, tid: str = TID) -> list[str]:
    """The two lines one observed flush produces: the flush, then its record."""
    return [flush(tid), record(seq, tid)]


def cut_tail(line: str) -> str:
    """The last line of a file cut mid-line: the final newline is gone."""
    return line.rstrip("\n")


def full_budget() -> list[str]:
    """Every flush with its record for seq 1..BUDGET, in order.

    The observer numbers records per process, so the only way to reach
    seq=BUDGET legitimately is to include the whole run before it.
    """
    return [line for seq in range(1, gen.BUDGET + 1) for line in paired(seq)]


def pair(lines: list[str], **kwargs) -> pfs.Pairing:
    return pfs.pair_lines(lines, **kwargs)


class PairingTests(unittest.TestCase):
    def test_larger_compiled_limit_has_to_be_supplied(self) -> None:
        line = record(1).replace("left=4095", "left=16383")
        with self.assertRaisesRegex(pfs.PairingError, "budget"):
            pair([flush(), line])
        self.assertEqual(pair([flush(), line], budget=16384).budget, 16384)

    def test_single_pair(self) -> None:
        pairing = pair(paired(1))
        self.assertEqual(len(pairing.flushes), 1)
        one = pairing.flushes[0]
        self.assertTrue(one.observed)
        self.assertEqual(one.seq, 1)
        self.assertEqual(one.state["site"], "glFlush")
        self.assertEqual(one.record.index, 1)
        self.assertEqual(pairing.budget, 4096)
        self.assertFalse(pairing.budget_used_up)

    def test_many_pairs_across_threads(self) -> None:
        # Strict file order: every flush on a thread is followed by its own record.
        lines = [
            *paired(1, TID),
            opengl("glBegin mode 8"),
            *paired(2, OTHER),
            *paired(3, TID),
        ]
        pairing = pair(lines)
        self.assertEqual([f.seq for f in pairing.flushes], [1, 2, 3])
        self.assertEqual([f.tid for f in pairing.flushes], [TID, OTHER, TID])
        self.assertEqual([f.ordinal for f in pairing.flushes], [1, 2, 3])

    def test_crlf_lines(self) -> None:
        pairing = pair([line.rstrip("\n") + "\r\n" for line in paired(1)])
        self.assertEqual(pairing.flushes[0].seq, 1)

    def test_every_retained_line_must_be_stamped(self) -> None:
        # Invariant 1: even a line the parser does not care about proves it
        # read the whole artefact; an unstamped one means the log is not what
        # the caller thinks it is.
        self.assertBadStamp(["glFlush\n"])
        self.assertBadStamp([*paired(1), "stray output\n"])

    def assertBadStamp(self, lines: list[str]) -> None:
        with self.assertRaises(pfs.PairingError) as caught:
            pair(lines)
        self.assertEqual(caught.exception.kind, "stamp", str(caught.exception))

    def test_unrecognised_lines_are_ignored(self) -> None:
        lines = [
            "660142.942:004c:err:ole:StdMarshalImpl_MarshalInterface Failed\n",
            "660142.942:004c:fixme:ole:CoMarshalInterface Failed\n",
            '660142.942:0044:trace:wgl:GL renderer "llvmpipe"\n',
        ] + paired(1)
        pairing = pair(lines)
        self.assertEqual(len(pairing.flushes), 1)
        self.assertEqual(pairing.flushes[0].record.index, 4)

    def test_text_around_a_record_is_refused(self) -> None:
        # Another part of Wine can print into the observer's line, which would
        # leave either a prefix or a suffix the record's own format does not
        # allow. Refusing both means a record that lost fields can never look
        # like a complete one. Trailing spaces from the message are fine.
        self.assertEqual(pair(paired(1)).flushes[0].seq, 1)
        self.assertEqual(
            pair([flush(), record(1).replace("\n", "  \n")]).flushes[0].seq, 1
        )
        prefixed = record(1).replace(
            "observer_on_flush ", "observer_on_flush err:ole:x ", 1
        )
        suffixed = record(1).replace("\n", " err:ole:x\n")
        for bad in (prefixed, suffixed):
            with self.assertRaises(pfs.PairingError) as caught:
                pair([flush(), bad])
            self.assertEqual(caught.exception.kind, "record", str(caught.exception))

    def test_trailing_space_in_flush_message(self) -> None:
        self.assertEqual(
            pair([f"{TIME}:{TID}:trace:opengl:glFlush \n", record(1)]).flushes[0].seq,
            1,
        )

    def test_non_flush_events_are_preserved_in_order(self) -> None:
        lines = [
            opengl("glCallList list 3"),
            flush(),
            record(1),
            opengl("glTranslatef x 1, y 2, z 3"),
            opengl("glClear mask 16384"),
            flush(),
            record(2),
        ]
        pairing = pair(lines)
        self.assertEqual(
            [e.line.message for e in pairing.events],
            ["glCallList list 3", "glTranslatef x 1, y 2, z 3", "glClear mask 16384"],
        )
        first, second = pairing.flushes
        self.assertEqual(
            [e.line.message for e in pfs.events_before(pairing, first)],
            ["glCallList list 3"],
        )
        self.assertEqual(len(pfs.events_before(pairing, second)), 3)

    def test_record_on_other_thread_is_not_used(self) -> None:
        # Invariant 4: a record printed while TID waits must not be taken by
        # file order; it is refused rather than paired with TID's flush.
        err = self.assert_wrong_thread(
            [flush(TID), flush(OTHER), record(1, OTHER), record(2, OTHER)]
        )
        self.assertEqual(err.where["tid"], OTHER)
        self.assertEqual(err.where["flush_tid"], TID)
        # The same shape, with the second record on TID's own thread, is fine.
        self.assertEqual(
            [f.observed for f in pair([flush(TID), record(1, TID)]).flushes], [True]
        )

    def assert_wrong_thread(self, lines: list[str]) -> pfs.PairingError:
        with self.assertRaises(pfs.PairingError) as caught:
            pair(lines)
        self.assertEqual(caught.exception.kind, "wrong-thread", str(caught.exception))
        return caught.exception

    def test_summary(self) -> None:
        pairing = pair([opengl("glCallList list 1"), *paired(1)])
        self.assertEqual(
            pfs.summary(pairing),
            {
                "budget": 4096,
                "lines": 3,
                "events": 1,
                "flushes": 1,
                "observed": 1,
                "unobserved": 0,
                "budget_used_up": False,
                "first_seq": 1,
                "last_seq": 1,
                "threads": [TID],
                "sites": ["glFlush"],
            },
        )


class FailClosedTests(unittest.TestCase):
    def assertKind(self, expected: str, lines: list[str], **kwargs) -> pfs.PairingError:
        with self.assertRaises(pfs.PairingError) as caught:
            pfs.pair_lines(lines, **kwargs)
        self.assertEqual(caught.exception.kind, expected, str(caught.exception))
        return caught.exception

    def test_record_line_with_another_line_run_into_it(self) -> None:
        # Lines interleaved on one stream can have the next writer's stamp
        # glued onto the end of the record, which the record format refuses.
        # That is an ambiguity, not a missing record.
        glued = (
            record(1).rstrip("\n") + "660143.139:0044:trace:opengl:glClear mask 16384\n"
        )
        err = self.assertKind("record", [flush(), glued])
        self.assertEqual(err.where["index"], 1)

    def test_same_thread_cannot_draw_until_the_record_is_written(self) -> None:
        operation = "glClear mask 16384"
        self.assertKind("interleaved-call", [flush(), opengl(operation), record(1)])
        result = pair([flush(), opengl(operation, OTHER), record(1)])
        self.assertEqual(len(result.observed), 1)
        self.assertEqual(len(result.events), 1)

    def test_bad_stamp(self) -> None:
        for bad in (
            "no stamp at all\n",
            "660143:0044:trace:opengl:glFlush\n",  # integer seconds
            "660143.104:trace:opengl:glFlush\n",  # no thread id
            "660143.104:0044:trace:glFlush\n",  # no message separator
            "660143.104:004Z:trace:opengl:glFlush\n",  # not hex
            "660143.104:004B:trace:opengl:glFlush\n",  # upper-case tid
            "-1.000:0044:trace:opengl:glFlush\n",  # negative time
        ):
            self.assertKind("stamp", [bad])

    def test_truncated_last_line(self) -> None:
        # A file cut mid-line ends in an unterminated line, whichever line that
        # is. The lost tail could have carried the record, so it is not a
        # missing record and not an orphan: the cut itself is reported.
        self.assertKind("truncated-line", [cut_tail(record(1))])
        self.assertKind("truncated-line", [flush(), cut_tail(record(1))])
        self.assertKind("truncated-line", [*paired(1), cut_tail(flush())])
        # A record cut inside its own body ("sh=0 df" lost its digits) is still
        # the cut that is reported, because the terminator is what is gone.
        self.assertKind("truncated-line", [flush(), cut_tail(record(1))[:-4]])

    def test_orphan_record(self) -> None:
        # A record with no flush at all.
        err = self.assertKind("orphan-record", [record(1)])
        self.assertEqual(err.where["tid"], TID)
        # A record after its flush was already paired.
        err = self.assertKind("orphan-record", [flush(), record(1), record(2)])
        self.assertIn("no unpaired flush", str(err))
        # A record on a thread with no waiting flush is an orphan even when
        # nothing else waits either.
        self.assertKind("orphan-record", [record(1, OTHER)])

    def test_double_record_for_one_flush(self) -> None:
        # Two records with different seq describe two flushes, not one.
        self.assertKind("sequence", [flush(), record(1), record(1)])

    def test_second_flush_before_record(self) -> None:
        # One record cannot describe two flushes on a thread. The second flush
        # is refused as soon as it arrives, before a record could be shared.
        err = self.assertKind("double-record", [flush(), flush(), record(1)])
        self.assertEqual(err.where["first_flush"], 0)

    def test_wrong_thread(self) -> None:
        # Two flushes wait; the record belongs to the older one but arrives on
        # the newer one's thread. File order alone would pair it wrongly.
        err = self.assertKind(
            "wrong-thread",
            [flush(TID), flush(OTHER), record(1, OTHER), record(2, OTHER)],
        )
        self.assertEqual(err.where["tid"], OTHER)
        self.assertIn("flush_tid", err.where)

    def test_sequence_gap(self) -> None:
        self.assertKind("sequence", [*paired(1), *paired(3)])

    def test_sequence_restart(self) -> None:
        self.assertKind("sequence", [*paired(1), *paired(2), *paired(1)])

    def test_first_record_not_one(self) -> None:
        self.assertKind("sequence", paired(2))

    def test_budget_left_mismatch(self) -> None:
        lines = [flush(), record(1).replace("left=4095", "left=4094")]
        err = self.assertKind("budget", lines)
        self.assertEqual(err.where["want"], 4095)

    def test_record_shape_is_checked(self) -> None:
        self.assertKind(
            "record",
            [flush(), f"{TIME}:{TID}:trace:wso_state:observer_on_flush WSO garbage\n"],
        )
        truncated = gen.sample_record(seq=1)[:-12]
        self.assertKind(
            "record",
            [flush(), f"{TIME}:{TID}:trace:wso_state:observer_on_flush {truncated}\n"],
        )

    def test_non_observer_wso_message(self) -> None:
        self.assertKind(
            "record", [f"{TIME}:{TID}:trace:wso_state:GL backend starting up\n"]
        )

    def test_missing_record_at_clean_eof(self) -> None:
        err = self.assertKind("truncated", [*paired(1), flush()])
        self.assertEqual(err.where["flush_index"], 2)

    def test_missing_record_after_many_pairs(self) -> None:
        self.assertKind("truncated", [*paired(1), *paired(2), flush()])

    def test_allow_state_free_tail_relaxes_only_when_budget_used(self) -> None:
        # A flush after the whole budget is accepted without a record, on any
        # thread, because the budget was already spent. The flag is not needed
        # for that, and the tail still carries no state.
        last = gen.BUDGET
        lines = [*full_budget(), flush(), flush(OTHER)]
        pairing = pfs.pair_lines(lines)
        self.assertTrue(pairing.budget_used_up)
        self.assertEqual(len(pairing.flushes), last + 2)
        self.assertEqual(pairing.observed[-1].seq, last)
        self.assertIsNone(pairing.flushes[last].seq)
        self.assertIsNone(pairing.flushes[last + 1].seq)

    def test_allow_flag_does_not_hide_a_record_after_the_budget(self) -> None:
        self.assertKind(
            "budget",
            [*full_budget(), flush(), record(gen.BUDGET)],
            allow_state_free_tail=True,
        )

    def test_allow_state_free_tail_still_needs_exhaustion(self) -> None:
        # The flag only skips the end-of-file check for a cleanly terminated
        # file. It does not make a mid-line cut, or a record after the budget,
        # acceptable.
        self.assertKind("truncated", [flush()], allow_state_free_tail=True)
        self.assertKind("truncated", [*paired(1), flush()], allow_state_free_tail=True)
        self.assertKind(
            "truncated-line",
            [*paired(1), flush(), cut_tail(record(1))],
            allow_state_free_tail=True,
        )

    def test_flush_after_left_zero_is_state_free(self) -> None:
        # left=0 on the final record means no record can follow, on any thread.
        last = gen.BUDGET
        pairing = pair([*full_budget(), flush(OTHER), opengl("glCallList list 9")])
        self.assertTrue(pairing.budget_used_up)
        self.assertEqual(len(pairing.flushes), last + 1)
        self.assertEqual([f.observed for f in pairing.flushes[-2:]], [True, False])
        self.assertEqual(len(pairing.events), 1)

    def test_record_after_budget_is_refused(self) -> None:
        # Once left=0 is seen, no record may follow at all.
        self.assertKind("budget", [*full_budget(), flush(), record(gen.BUDGET)])


class RealShapeTests(unittest.TestCase):
    def test_full_budget_sequence_between_1_and_budget(self) -> None:
        # seq 1 and seq BUDGET are the boundaries the budget arithmetic allows.
        self.assertEqual(pair([flush(), record(1)]).flushes[0].seq, 1)
        self.assertEqual(pair(full_budget()).flushes[-1].seq, gen.BUDGET)
        self.assertEqual(
            gen.sample_record(seq=gen.BUDGET).split()[1], f"seq={gen.BUDGET}"
        )
        self.assertIn("left=0", gen.sample_record(seq=gen.BUDGET))

    def test_budget_matches_observer(self) -> None:
        self.assertEqual(pfs.BUDGET, gen.BUDGET)
        self.assertIn(pfs.OBSERVER_SITE, gen.SITES)


class CommandLineTests(unittest.TestCase):
    def write(self, lines: list[str]) -> Path:
        handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - closed just below
            "w", suffix=".log", delete=False, encoding="utf-8", dir="/tmp/opencode"
        )
        self.addCleanup(Path(handle.name).unlink)
        with handle:
            handle.writelines(lines)
        return Path(handle.name)

    def run_cli(self, path: Path, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = out, err
        try:
            code = pfs.main([str(path), *extra])
        finally:
            sys.stdout, sys.stderr = old
        return code, out.getvalue(), err.getvalue()

    def test_ok(self) -> None:
        code, out, err = self.run_cli(
            self.write([opengl("glCallList list 1"), *paired(1)])
        )
        self.assertEqual((code, err), (0, ""))
        report = json.loads(out)
        self.assertEqual(report["flushes"], 1)
        self.assertEqual(report["observed"], 1)

    def test_violation(self) -> None:
        code, out, err = self.run_cli(self.write([record(1)]))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("orphan-record", err)

    def test_not_utf8(self) -> None:
        path = Path("/tmp/opencode/not-utf8.log")
        path.write_bytes(b"660143.104:0044:trace:opengl:glFlush\n\xff\n")
        self.addCleanup(path.unlink)
        code, out, err = self.run_cli(path)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("UTF-8", err)

    def test_unreadable(self) -> None:
        code, out, err = self.run_cli(Path("/tmp/opencode/does-not-exist.log"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot read", err)

    def test_allow_flag(self) -> None:
        path = self.write([*paired(1), flush()])
        self.assertEqual(self.run_cli(path)[0], 1)
        self.assertEqual(
            self.run_cli(path, "--allow-state-free-tail")[0], 1
        )  # not exhausted
        path = self.write([*full_budget(), flush()])
        self.assertEqual(self.run_cli(path)[0], 0)
        self.assertEqual(self.run_cli(path, "--allow-state-free-tail")[0], 0)


if __name__ == "__main__":
    unittest.main()
