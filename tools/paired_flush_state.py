#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pair Wine +opengl flush events with the +wso_state record taken on the flush.

A retained paired log is one text stream: the debug output of Wine with
``+timestamp,+opengl,+wso_state``, where the
parent has already thrown away lines it does not need. Every line that survives
keeps its leading ``<timestamp>:<tid>:<channel>:`` stamp. Two kinds of line
matter here:

* ``<t>:<tid>:trace:opengl:glFlush`` -- the flush event, one per successful
  driver flush. The observer patched in by
  ``tools/patch_wine_state_observer.py`` runs right after it.
* ``<t>:<tid>:trace:wso_state:observer_on_flush WSO seq=...`` -- the state the
  observer read back, parsed by ``patch_wine_state_observer.parse_record``.

This module answers one question, and refuses to guess: which recorded state
belongs to which flush? Wine stamps every line with the thread id that printed
it, and the observer prints its record synchronously, on the same thread, after
the flush returns. So the answer is: the WSO record that comes next in the file,
on the same thread, with the next sequence number. A state is never paired with
a flush on a different thread, and never by timestamp alone; timestamps are
carried through for callers that need them, not used to match.

The invariants a log must satisfy (each violation fails closed, see the
``PairingError.kind`` of the exception):

1. Stamp. Every retained line starts with a ``<seconds>:<tid>:`` stamp. The
   timestamp is a non-negative decimal number with a fractional part, the thread
   id is non-empty lower-case hexadecimal, and neither field contains ``:``.
2. Flush. A line whose channel is ``opengl`` and whose message is exactly
   ``glFlush`` is a flush event. Repeated flushes from two threads may
   interleave freely; each is paired on its own thread.
3. Observer record. The message of a ``wso_state`` line starts with the
   complete ``WSO ...`` record and has nothing after it but whitespace
   (``record``). A message with anything else before or after the record is
   refused: another part of Wine printed into the same line, and a record that
   ran into that text cannot be told apart from one that lost fields. A
   ``wso_state`` message without the record prefix at all is refused too.
4. Same thread. The record for a flush is printed by the same thread as the
   flush (``wrong-thread``). A subsequent OpenGL call on that same thread
   cannot appear before its synchronous record (``interleaved-call``).
5. Sequence starts at 1. The observer numbers records per process with a static
   counter, so the first record in the log has ``seq=1`` and each later record
   has ``seq`` one larger than the previous record in the file, whatever thread
   printed it (``sequence``).
6. No reentrant flush. A second ``glFlush`` from a thread whose previous flush
   still waits for its record means one record could describe two flushes, so
   it is an error (``double-record``). This also catches a flush line lost
   between two records, because that would show up as two flushes and one
   record.
7. Budget. ``left`` starts at ``BUDGET - 1`` for ``seq=1`` and decreases by one
   per record. It may not increase, stay equal for a new record, or be larger
   than the budget allows (``budget``).
8. No orphan. A record with no unpaired flush on its thread is an error
   (``orphan-record``). This also catches a flush line lost before it.
9. No missing state inside the budget. Before the observer has used its whole
   budget, a flush must be followed by its record. If one is not found, the log
   is truncated or the record is missing (``truncated``). Truncation is told
   apart from a missing record only by where the file stops: a final line
   without a terminator is a cut in the middle of a line (``truncated-line``),
   because the lost tail could itself have carried the record; a clean end at a
   line boundary is a cut between lines (``truncated``). In both cases the
   flush is genuinely unobservable.
10. Tail without state. Once the observer's budget is used up it prints nothing
    more (``observer_sent >= OBSERVER_BUDGET`` in the injected C), so flushes
    after the last record are legal and are paired with ``state=None``
    (``budget_exhausted``). They are only legal after the budget is actually
    known to be used up, either by the last record's ``left=0`` or by
    ``BUDGET`` records having been seen. A flush after an exhausted budget may
    come on any thread.

What is deliberately not done here: no frame, phase, material or geometry
logic. The ordered non-flush OpenGL events (``glCallList``, ``glBegin``, ...)
are kept in the result because callers need them to know what a flush
presented; their payload is not interpreted. The helper ``events_before``
slices them by file position, so a caller can ask "what happened before this
flush" without this module knowing what any of it means.

Exit status of the command line: 0 the log satisfies the invariants, 1 it
violates them (violation printed on stderr), 2 the log could not be read or a
record carries a site with no observer entry. ``--allow-state-free-tail``
exists only to make a deliberately cut artefact that happens to end cleanly at
a line boundary, after the budget is already used up, pass the end-of-file
check; it does not excuse a cut mid-line, a clean end before exhaustion, or a
record after the budget. Without it, an artifact that stops before the last
record is reported as ``truncated``. The summary is one
JSON object on stdout (counts, sequence range, threads, record sites); raw
records are left to the caller.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

if __package__:
    from .patch_wine_state_observer import BUDGET, SITES, parse_record
else:
    from patch_wine_state_observer import BUDGET, SITES, parse_record


FLUSH_EVENT = "glFlush"
OBSERVER_SITE = "glFlush"  # SITES of the observer, which only hooks glFlush
OPENGL_CHANNEL = "opengl"
STATE_CHANNEL = "wso_state"
RECORD_TAG = "WSO "
RECORD_CALL = "observer_on_flush "  # the observer's printf prefix


class PairingError(ValueError):
    """A retained log breaks a pairing invariant. ``kind`` names which one."""

    def __init__(self, kind: str, message: str, **where: object) -> None:
        self.kind = kind
        self.where = where
        detail = ", ".join(f"{k}={v!r}" for k, v in where.items())
        super().__init__(f"{kind}: {message}" + (f" ({detail})" if detail else ""))


@dataclass(frozen=True, slots=True)
class Line:
    """One stamped line of a retained log.

    ``index`` is the 0-based line number in the file. ``tid`` is the raw thread
    id text, so a caller never has to normalise it. ``message`` is the text
    after the channel prefix, with trailing newline and whitespace removed.
    """

    index: int
    timestamp: float
    tid: str
    channel: str
    message: str


@dataclass(frozen=True, slots=True)
class Event:
    """A non-WSO OpenGL trace line, kept in file order for callers."""

    line: Line

    @property
    def index(self) -> int:
        return self.line.index

    @property
    def timestamp(self) -> float:
        return self.line.timestamp

    @property
    def tid(self) -> str:
        return self.line.tid


@dataclass(frozen=True, slots=True)
class Flush:
    """A glFlush event, with the state the observer read after it.

    ``state`` is ``None`` only when the observer's budget was already used up
    when this flush ran, so no record could exist (invariant 10). ``record``
    is the raw observer line that produced ``state``. ``ordinal`` counts
    flushes from 1 in file order across all threads.
    """

    line: Line
    ordinal: int
    state: dict[str, object] | None
    record: Line | None

    @property
    def index(self) -> int:
        return self.line.index

    @property
    def timestamp(self) -> float:
        return self.line.timestamp

    @property
    def tid(self) -> str:
        return self.line.tid

    @property
    def seq(self) -> int | None:
        return None if self.state is None else int(self.state["seq"])

    @property
    def observed(self) -> bool:
        return self.state is not None


@dataclass(frozen=True, slots=True)
class Pairing:
    """Everything the parser understood from one log.

    ``lines`` is every recognised line in file order, for slicing by position.
    ``flushes`` are in file order. ``events`` are the non-flush OpenGL lines
    in file order. ``budget_used_up`` is True when this log proves the observer
    had sent all its records by the end (by ``left=0`` or by record count).
    """

    lines: tuple[Line, ...]
    flushes: tuple[Flush, ...]
    events: tuple[Event, ...]
    budget: int
    budget_used_up: bool

    @property
    def observed(self) -> tuple[Flush, ...]:
        return tuple(f for f in self.flushes if f.observed)

    @property
    def unobserved(self) -> tuple[Flush, ...]:
        return tuple(f for f in self.flushes if not f.observed)


# Wine's format is <seconds>.<milliseconds>:<tid>:<level>:<name>:<message>,
# with the debug channel split into a level and a name (for example
# trace:opengl) and the message free to contain colons. Both colon-free fields
# after the tid are matched, so "trace:opengl:glFlush" gives channel
# "opengl" and message "glFlush", not channel "trace".
_STAMP = re.compile(
    r"^(?P<ts>[0-9]+(?:\.[0-9]*)?|\.[0-9]+):"
    r"(?P<tid>[0-9a-f]+):"
    r"(?P<level>[^:]+):"
    r"(?P<channel>[^:]+):"
    r"(?P<msg>.*)$"
)
_TIMESTAMP = re.compile(r"[0-9]+\.[0-9]*")


def split_line(index: int, raw: str) -> Line:
    """Split one stamped line into its parts. Raises ``PairingError('stamp')``.

    ``raw`` is the line without its line ending. The timestamp must be a
    non-negative decimal number with a fractional part: Wine's ``+timestamp``
    prints seconds since boot as ``%u.%03u``, so a bare integer would not be
    that format. The thread id is lower-case hexadecimal as Wine prints it
    (``%04x``); upper case is rejected rather than normalised, because two
    spellings of one thread would break exact-thread pairing silently.
    """
    match = _STAMP.fullmatch(raw)
    if match is None:
        raise PairingError(
            "stamp",
            "line does not start with <seconds>:<tid>:<channel>:",
            index=index,
            head=raw[:60],
        )
    if not _TIMESTAMP.fullmatch(match["ts"]):
        raise PairingError("stamp", "timestamp has no fractional part", index=index)
    return Line(
        index=index,
        timestamp=float(match["ts"]),
        tid=match["tid"],
        channel=match["channel"],
        message=match["msg"].rstrip(),
    )


def _record_state(line: Line) -> dict[str, object] | None:
    """Return the parsed state of a ``wso_state`` message, or None if not WSO.

    The observer prints its record as the whole message after
    ``observer_on_flush``. A message that starts with the record and continues
    with trailing whitespace is fine; anything else after it means another part
    of Wine printed into the same line, which the parser cannot tell apart from
    lost record fields, so the line is refused. A ``wso_state`` message that
    does not start with the record at all is also refused: it means the observer
    printed something this module does not understand.
    """
    if line.channel != STATE_CHANNEL:
        return None
    message = line.message.removeprefix(RECORD_CALL)
    if not message.startswith(RECORD_TAG):
        raise PairingError(
            "record",
            "wso_state line does not start with the observer record",
            index=line.index,
            head=line.message[:60],
        )
    try:
        return parse_record(message)
    except ValueError as exc:
        raise PairingError("record", str(exc), index=line.index) from exc


# A line without a terminator can only be the final element an iterable yields,
# because Python's text iteration always returns a terminator on every earlier
# one. That is how a cut-line artefact is told apart from a cleanly ended one.


def _check_budget(
    record: Line, state: dict[str, object], previous: dict[str, object] | None, budget: int
):
    seq, left = int(state["seq"]), int(state["left"])
    if seq < 1:
        raise PairingError(
            "sequence", "seq must start at 1", index=record.index, seq=seq
        )
    if previous is None:
        if seq != 1:
            raise PairingError(
                "sequence", "first record must have seq=1", index=record.index, seq=seq
            )
    elif seq != int(previous["seq"]) + 1:
        raise PairingError(
            "sequence",
            "record sequence is not contiguous from 1",
            index=record.index,
            seq=seq,
            previous=int(previous["seq"]),
        )
    allowed = budget - seq
    if allowed < 0:
        raise PairingError(
            "budget", "more records than the budget", index=record.index, seq=seq
        )
    if left != allowed:
        raise PairingError(
            "budget",
            "left does not match BUDGET - seq",
            index=record.index,
            seq=seq,
            left=left,
            want=allowed,
        )


def pair_lines(
    source: IO[str] | Iterable[str], *, allow_state_free_tail: bool = False,
    budget: int = BUDGET,
) -> Pairing:
    """Pair every flush in ``source`` with its observer record.

    ``source`` is an iterable of lines, with or without line endings, such as
    an opened text file. ``allow_state_free_tail`` permits the file to end,
    cleanly at a line boundary, right after a flush once the budget is used up,
    so that flush legitimately has no record. A file that ends mid-line is
    always a truncation, flag or not, and so is a clean end before exhaustion.
    ``budget`` is the known limit compiled into the module for this run. The
    parser does not infer it from a possibly incomplete log.
    """
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise ValueError("observer budget must be a positive integer")
    parsed: list[Line] = []
    events: list[Event] = []
    flushes: list[Flush] = []
    pending: dict[str, int] = {}
    previous_state: dict[str, object] | None = None
    budget_used_up = False
    ends_mid_line = False

    for index, raw in enumerate(source):
        if not isinstance(raw, str):
            raise TypeError(f"line {index} is not text: {type(raw).__name__}")
        text = raw
        if text.endswith("\n"):
            text = text[:-1]
            text = text.removesuffix("\r")
            ends_mid_line = False
        else:
            ends_mid_line = bool(text)
        line = split_line(index, text)

        if ends_mid_line:
            # The iterable stopped without a terminator, so this is the last
            # line and it was cut. Its content may be a flush missing nothing or
            # a record missing its "df=..." tail, and the two cannot be told
            # apart. Report the cut itself, which is always true, and do not
            # try to interpret the line. ``lines`` keeps it so a caller can see
            # what was there.
            parsed.append(line)
            raise PairingError(
                "truncated-line",
                "log ends mid-line; the final line has no terminator",
                index=index,
                head=text[:60],
            )
        state = _record_state(line)
        if state is not None:
            if budget_used_up:
                # Checked before sequence: the budget explanation is the true
                # cause of any sequence drift that follows it.
                raise PairingError(
                    "budget",
                    "record printed after the budget was used up",
                    index=line.index,
                    seq=state["seq"],
                )
            _check_budget(line, state, previous_state, budget)
            if pending.get(line.tid) is not None:
                owner = pending.pop(line.tid)
            elif pending:
                # A record on a thread that is not waiting while another is:
                # this is the cross-thread case a timestamp match would miss.
                raise PairingError(
                    "wrong-thread",
                    "observer record is on a thread with no waiting flush",
                    index=line.index,
                    tid=line.tid,
                    seq=state["seq"],
                    flush_tid=next(iter(pending)),
                    flush_index=flushes[next(iter(pending.values()))].index,
                )
            else:
                raise PairingError(
                    "orphan-record",
                    "observer record has no unpaired flush on its thread",
                    index=line.index,
                    tid=line.tid,
                    seq=state["seq"],
                )
            parsed.append(line)
            previous_state = state
            order = flushes[owner].ordinal
            flushes[owner] = Flush(flushes[owner].line, order, state, line)
            if int(state["left"]) == 0:
                budget_used_up = True
            continue

        if line.channel != OPENGL_CHANNEL:
            # Recognised but not ours: backend lines, errors, and so on. They
            # are not kept, so every line in the result made a decision.
            continue
        parsed.append(line)
        if line.message != FLUSH_EVENT:
            if line.tid in pending:
                raise PairingError(
                    "interleaved-call",
                    "same-thread OpenGL call precedes the waiting flush's record",
                    index=line.index,
                    flush_index=flushes[pending[line.tid]].index,
                )
            events.append(Event(line))
            continue

        ordinal = len(flushes) + 1
        if line.tid in pending:
            raise PairingError(
                "double-record",
                "second flush on a thread whose earlier flush has no record yet",
                index=line.index,
                tid=line.tid,
                first_flush=flushes[pending[line.tid]].index,
            )
        flushes.append(Flush(line, ordinal, None, None))
        if budget_used_up:
            # Invariant 10: no record can come for this flush, on any thread.
            continue
        pending[line.tid] = len(flushes) - 1

    # At end of file, any thread still waiting for a record either had it cut
    # (a mid-line end) or the file stopped before it arrived. A mid-line end is
    # always reported, because it is proof the artefact is incomplete. A clean
    # end is only excused when the caller says a deliberate budget cut is
    # expected *and* the budget was in fact used up; the flag alone never
    # accepts a flush the observer could have described.
    if pending:
        first = min(pending.values())
        if not (allow_state_free_tail and budget_used_up):
            detail = (
                "a flush waits for its record at a clean end, and the budget "
                "was not used up"
                if allow_state_free_tail
                else "log ends while a flush waits for its observer record"
            )
            raise PairingError(
                "truncated",
                detail,
                flush_index=flushes[first].index,
                tid=flushes[first].tid,
                last_line=None if not parsed else parsed[-1].index,
            )
    return Pairing(
        lines=tuple(parsed),
        flushes=tuple(flushes),
        events=tuple(events),
        budget=budget,
        budget_used_up=budget_used_up,
    )


def pair_file(path: Path, *, allow_state_free_tail: bool = False, budget: int = BUDGET) -> Pairing:
    """Read a retained log as UTF-8 text and pair it. Bad bytes are an error."""
    with Path(path).open(encoding="utf-8", errors="strict") as handle:
        return pair_lines(handle, allow_state_free_tail=allow_state_free_tail, budget=budget)


def events_before(pairing: Pairing, flush: Flush) -> tuple[Event, ...]:
    """Every preserved non-flush OpenGL event earlier in the file than ``flush``."""
    return tuple(e for e in pairing.events if e.index < flush.index)


def summary(pairing: Pairing) -> dict[str, object]:
    """A JSON-ready description of a pairing, for reports and tests."""
    observed = [f for f in pairing.flushes if f.observed]
    return {
        "budget": pairing.budget,
        "lines": len(pairing.lines),
        "events": len(pairing.events),
        "flushes": len(pairing.flushes),
        "observed": len(observed),
        "unobserved": len(pairing.flushes) - len(observed),
        "budget_used_up": pairing.budget_used_up,
        "first_seq": None if not observed else observed[0].seq,
        "last_seq": None if not observed else observed[-1].seq,
        "threads": sorted({f.tid for f in pairing.flushes}),
        "sites": sorted({str(f.state["site"]) for f in observed}),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path, help="retained Wine text log")
    parser.add_argument("--budget", type=int, default=BUDGET,
                        help="known compiled observer record cap")
    parser.add_argument(
        "--allow-state-free-tail",
        action="store_true",
        help=(
            "accept a clean end at a line boundary after the observer budget "
            "is used up, instead of reporting the waiting flush as truncated"
        ),
    )
    args = parser.parse_args(argv)
    try:
        pairing = pair_file(args.log, allow_state_free_tail=args.allow_state_free_tail, budget=args.budget)
    except OSError as exc:
        print(f"cannot read {args.log}: {exc}", file=sys.stderr)
        return 2
    except UnicodeDecodeError as exc:
        print(f"cannot read {args.log} as UTF-8 text: {exc}", file=sys.stderr)
        return 2
    except PairingError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    report = summary(pairing)
    for flush in pairing.observed:
        site = flush.state["site"]
        if site not in SITES:
            print(
                f"line {flush.record.index}: unexpected site {site!r}", file=sys.stderr
            )
            return 1
        if site != OBSERVER_SITE:
            print(
                f"line {flush.record.index}: no known observer for site {site!r}",
                file=sys.stderr,
            )
            return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
