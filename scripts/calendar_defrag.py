#!/usr/bin/env python3
"""calendar-defrag — the shape of the day, not the size of the load.

A day with four hours booked can be completely unusable, and a day with six can
be fine. What decides it is not how much is booked, it is the size of what is
left. Four one-hour meetings scattered across a day leave nothing you can think
in; the same four stacked together leave an afternoon.

So this measures fragmentation, not load. Per day it finds the free gaps, how big
each one is, and how much free time is stranded in pieces too short to use — the
twenty minutes between two meetings that reads as free on a grid and is worth
nothing in practice. Then it proposes a consolidated shape.

It proposes only. Every suggestion here is an alternative shape, not a report
that anything was moved. Offline, read-only: it cannot accept, decline, move, or
book anything, and it does not defragment your calendar for you — it shows you
what defragmenting it would buy.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from scoutkit import (  # noqa: E402
    events_by_local_day,
    Event,
    Finding,
    Interval,
    Report,
    Severity,
    WorkingHours,
    busy_intervals,
    covers_working_day,
    free_gaps,
    load_events,
    parse_zone_offsets,
    pseudonym,
    truncate,
    working_day_bounds,
)
from scoutkit.cli import run  # noqa: E402
from scoutkit.io import EvidenceError  # noqa: E402

SKILL = "calendar-defrag"
TITLE = "Calendar Defrag — the shape of the day, not the size of the load"

# Below this a free gap is stranded: technically open, too short to start in.
DEFAULT_MIN_USABLE_MINUTES = 30
# An unbroken block shorter than this is not thinking time.
DEFAULT_FOCUS_MINUTES = 90
# This many short gaps in a day is a switching-cost problem in its own right.
SWITCHING_GAP_LIMIT = 3
# Past this share of free time lost to fragments, the day's free time is a lie.
STRANDED_MAJORITY = 0.5
# Fragmentation is "the series' fault" once recurring meetings own this much of it.
RECURRING_SHARE = 0.6
# A window has to keep recurring on this many days before it is a pattern.
PERSISTENT_DAYS = 3
# Granularity for the cross-day recurring-window scan.
SLOT_MINUTES = 30


def _label(event: Event, anonymize: bool) -> str:
    return f"meeting {pseudonym(event.event_id or event.subject, prefix='Event')}" if anonymize \
        else truncate(event.subject or "(no subject)", 70)


def _hhmm(moment: datetime, offset_minutes: int) -> str:
    return (moment + timedelta(minutes=offset_minutes)).strftime("%H:%M")


def _shape(start: datetime, end: datetime, offset_minutes: int) -> str:
    return f"{_hhmm(start, offset_minutes)}\u2013{_hhmm(end, offset_minutes)}"


def analyze(args: argparse.Namespace) -> Report:
    offsets = parse_zone_offsets(getattr(args, "zone_offset", None))
    events = load_events(args.input, me=getattr(args, "me", "") or "", zone_offsets=offsets)

    hours = WorkingHours(
        start_hour=float(getattr(args, "day_start", 9.0) or 9.0),
        end_hour=float(getattr(args, "day_end", 17.0) or 17.0),
        utc_offset_minutes=int(getattr(args, "offset_minutes", 0) or 0),
    )
    if hours.end_hour <= hours.start_hour:
        raise EvidenceError("--day-end must be later than --day-start")

    min_usable = max(5, int(getattr(args, "min_usable_minutes", DEFAULT_MIN_USABLE_MINUTES)
                            or DEFAULT_MIN_USABLE_MINUTES))
    focus_minutes = max(15, int(getattr(args, "focus_minutes", DEFAULT_FOCUS_MINUTES)
                                or DEFAULT_FOCUS_MINUTES))
    offset = hours.utc_offset_minutes
    anonymize = bool(getattr(args, "anonymize", False))

    report = Report(skill=SKILL, subject=Path(args.input).name)

    def add(code: str, severity: str, title: str, detail: str, locator: str, fix: str,
            evidence: str = "") -> None:
        report.add(Finding(code=code, severity=severity, title=title, detail=detail,
                           locator=locator, evidence=evidence, recommendation=fix))

    live = [e for e in events if not e.is_cancelled and e.start and e.end]
    if not live:
        report.summary = {"events": len(events), "days": 0}
        report.note("Every event in this export is cancelled or undated; there is no day to defragment.")
        report.decide_verdict()
        return report

    # Every local date an event touches, not merely the one it starts on.
    by_day = events_by_local_day(live, hours)

    window_minutes = hours.minutes_per_day
    days: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    day_firm: dict[date, list[Interval]] = {}
    fragmented: set[date] = set()
    unresolved_days: list[date] = []
    total_booked = 0
    total_capacity = 0
    total_stranded = 0

    for day in sorted(by_day):
        todays = by_day[day]
        window = working_day_bounds(day, hours)
        workday = hours.is_workday(day)

        blocking_oof = [e for e in todays if e.is_out_of_office and covers_working_day(e, day, hours)]
        partial_oof = [e for e in todays if e.is_out_of_office and e not in blocking_oof]
        meetings = [e for e in todays if e.blocks_time and not e.is_out_of_office
                    and e.interval and e.minutes > 0 and e.interval.overlaps(window)]

        firm = busy_intervals(todays)
        booked = sum(iv.overlap_minutes(window) for iv in firm)
        gaps = [g for g in free_gaps(window, firm) if g.minutes > 0]
        free_total = sum(g.minutes for g in gaps)
        short = [g for g in gaps if g.minutes < min_usable]
        stranded = sum(g.minutes for g in short)
        largest = max((g.minutes for g in gaps), default=0)
        unresolved = [e for e in todays if e.is_unresolved and not e.is_out_of_office]

        if workday and not blocking_oof:
            total_capacity += window_minutes
            total_booked += booked
            total_stranded += stranded
            day_firm[day] = firm
            if unresolved:
                unresolved_days.append(day)

        days.append({
            "date": day.isoformat(),
            "weekday": day.strftime("%A"),
            "workday": workday,
            "out_of_office": bool(blocking_oof),
            "partial_oof_minutes": sum(e.minutes for e in partial_oof),
            "meetings": len(meetings),
            "booked_minutes": booked,
            "free_minutes": free_total,
            "gaps": len(gaps),
            "short_gaps": len(short),
            "stranded_minutes": stranded,
            "largest_free_block": largest,
            "has_focus_block": largest >= focus_minutes,
            "unanswered": len(unresolved),
        })

        if blocking_oof or not workday or booked <= 0:
            continue

        # CD001 — free time that is technically there and practically gone.
        if (free_total > 0 and len(gaps) >= 2 and stranded >= min_usable
                and stranded >= STRANDED_MAJORITY * free_total):
            fragmented.add(day)
            add("CD001", Severity.HIGH, "Most of the day's free time is stranded in fragments",
                f"{day.isoformat()} ({day.strftime('%A')}) has {free_total} free minutes on paper, "
                f"but {stranded} of them are in gaps under {min_usable} minutes — too short to start "
                f"anything in. The day reads as {free_total // 60}h free and is worth almost none of it.",
                day.isoformat(),
                "Propose pulling two meetings together so the freed time lands in one block instead "
                "of scattered minutes. Nothing here is moved for you.",
                f"{len(short)} stranded gap(s) totalling {stranded}m")

        # CD002 — no single block long enough to think in.
        if largest < focus_minutes:
            fragmented.add(day)
            add("CD002", Severity.HIGH, "No gap long enough to do focused work",
                f"{day.isoformat()} ({day.strftime('%A')}) has {booked} minutes booked and its "
                f"longest unbroken free run is {largest} minutes — under the {focus_minutes} it takes "
                f"to start anything that needs concentration. Nothing deep can survive this day.",
                day.isoformat(),
                f"Propose consolidating meetings to open a single block of at least {focus_minutes} "
                f"minutes. This tool only proposes the shape; it moves nothing.",
                f"longest free block {largest}m")

        # CD003 — one meeting splitting an otherwise clear half-day.
        mid = window.start + (window.end - window.start) / 2
        for name, half in (("morning", Interval(window.start, mid)),
                           ("afternoon", Interval(mid, window.end))):
            overlapping = [e for e in meetings if e.interval and e.interval.overlaps(half)]
            if len(overlapping) != 1:
                continue
            splitter = overlapping[0]
            clip_start = max(splitter.start, half.start)
            clip_end = min(splitter.end, half.end)
            if clip_start <= half.start or clip_end >= half.end:
                continue
            gap_before = int((clip_start - half.start).total_seconds() // 60)
            gap_after = int((half.end - clip_end).total_seconds() // 60)
            merged = gap_before + gap_after
            if merged >= focus_minutes and max(gap_before, gap_after) < focus_minutes:
                fragmented.add(day)
                add("CD003", Severity.MEDIUM, "A single meeting is splitting a clear half-day",
                    f"{_label(splitter, anonymize)} sits in the middle of an otherwise open "
                    f"{name} on {day.isoformat()}, leaving {gap_before}m before it and {gap_after}m "
                    f"after — two fragments where one {merged}m block would fit. This is the single "
                    f"highest-value move on the day.",
                    f"{day.isoformat()} {name}",
                    f"Propose moving this one meeting to {_hhmm(half.start, offset)} or "
                    f"{_hhmm(half.end, offset)} to open one {merged}m block. Proposal only.",
                    f"{_shape(splitter.start, splitter.end, offset)}")

        # CD004 — many short gaps: the switching cost of a choppy day.
        if len(short) >= SWITCHING_GAP_LIMIT:
            fragmented.add(day)
            add("CD004", Severity.MEDIUM, "A day chopped into many short gaps",
                f"{day.isoformat()} ({day.strftime('%A')}) has {len(short)} separate gaps under "
                f"{min_usable} minutes. Each is a context switch you pay for and cannot use, and "
                f"together they are {stranded} minutes spent arriving and leaving.",
                day.isoformat(),
                "Propose grouping meetings back-to-back so the breaks between them combine into "
                "usable time rather than dead minutes. Nothing is rescheduled here.",
                f"{len(short)} gaps under {min_usable}m")

        # CD005 — the day could become one meeting block plus one free block.
        if len(meetings) >= 2 and largest < focus_minutes and not partial_oof:
            freed = window_minutes - booked
            if freed >= focus_minutes:
                block_end = window.start + timedelta(minutes=booked)
                fragmented.add(day)
                proposed = (f"meetings {_shape(window.start, block_end, offset)}, "
                            f"clear {_shape(block_end, window.end, offset)} ({freed}m)")
                add("CD005", Severity.MEDIUM, "The day's meetings could consolidate into one block",
                    f"The {len(meetings)} meetings on {day.isoformat()} total {booked} minutes. Stacked "
                    f"contiguously they would run {_shape(window.start, block_end, offset)} and leave "
                    f"{freed} minutes clear from {_hhmm(block_end, offset)} — a proposed shape, not a "
                    f"change made.",
                    day.isoformat(),
                    f"Consider proposing this shape: {proposed}. The tool never moves the meetings; "
                    f"it shows what moving them would open.",
                    proposed)
                proposals.append({
                    "date": day.isoformat(),
                    "meetings": len(meetings),
                    "booked_minutes": booked,
                    "freed_minutes": freed,
                    "proposed_block": _shape(window.start, block_end, offset),
                    "proposed_free": _shape(block_end, window.end, offset),
                })

        # CD007 — the fragmentation is the recurring series', so the fix is too.
        if len(meetings) >= 2 and largest < focus_minutes:
            recurring = [e for e in meetings if e.is_recurring]
            meeting_minutes = sum(e.interval.overlap_minutes(window) for e in meetings)
            recurring_minutes = sum(e.interval.overlap_minutes(window) for e in recurring)
            if len(recurring) >= 2 and meeting_minutes > 0 \
                    and recurring_minutes >= RECURRING_SHARE * meeting_minutes:
                fragmented.add(day)
                names = "; ".join(sorted({_label(e, anonymize) for e in recurring}))
                add("CD007", Severity.MEDIUM, "The fragmentation is caused by recurring series",
                    f"{recurring_minutes} of the {meeting_minutes} booked minutes on {day.isoformat()} "
                    f"come from {len(recurring)} recurring meeting(s). Moving today's copies fixes one "
                    f"day; the shape returns next week until the series themselves change.",
                    day.isoformat(),
                    "Propose editing the recurring series rather than the single occurrences — a "
                    "one-time change that holds. This tool edits nothing.",
                    names)

    # CD008 — unresolved invitations leave the day's real shape uncertain.
    if unresolved_days:
        listed = ", ".join(d.isoformat() for d in sorted(set(unresolved_days)))
        add("CD008", Severity.LOW, "Unresolved invitations make the shape uncertain",
            f"{len(set(unresolved_days))} day(s) carry invitations that are neither accepted nor "
            f"declined. Until they are answered, each day's fragmentation is a floor: accepting one "
            f"can split a block you were counting on.",
            listed,
            "Answer the open invitations, then re-run. Treat the current gaps as the best case.",
            listed)

    # CD006 — a usable window that keeps going unclaimed across several days.
    recurring_windows: list[dict[str, Any]] = []
    analyzable = sorted(day_firm)
    if len(analyzable) >= PERSISTENT_DAYS:
        slot_count = max(1, int(round(window_minutes / SLOT_MINUTES)))
        slot_days: list[set[date]] = [set() for _ in range(slot_count)]
        for day in analyzable:
            base = working_day_bounds(day, hours).start
            firm = day_firm[day]
            for index in range(slot_count):
                slot = Interval(base + timedelta(minutes=index * SLOT_MINUTES),
                                base + timedelta(minutes=(index + 1) * SLOT_MINUTES))
                if not any(iv.overlaps(slot) for iv in firm):
                    slot_days[index].add(day)

        index = 0
        while index < slot_count:
            if len(slot_days[index]) < PERSISTENT_DAYS:
                index += 1
                continue
            end = index
            shared = set(slot_days[index])
            while end + 1 < slot_count and len(slot_days[end + 1] & shared) >= PERSISTENT_DAYS:
                shared &= slot_days[end + 1]
                end += 1
            length = (end - index + 1) * SLOT_MINUTES
            if length >= min_usable and len(shared) >= PERSISTENT_DAYS:
                start_min = int(hours.start_hour * 60) + index * SLOT_MINUTES
                recurring_windows.append({
                    "start": f"{start_min // 60:02d}:{start_min % 60:02d}",
                    "end": f"{(start_min + length) // 60:02d}:{(start_min + length) % 60:02d}",
                    "minutes": length,
                    "days": sorted(d.isoformat() for d in shared),
                    "day_count": len(shared),
                })
            index = end + 1

        if recurring_windows:
            best = max(recurring_windows, key=lambda w: (w["minutes"], w["day_count"]))
            best = min([w for w in recurring_windows
                        if w["minutes"] == best["minutes"] and w["day_count"] == best["day_count"]],
                       key=lambda w: w["start"])
            add("CD006", Severity.LOW, "A usable window that keeps going unclaimed",
                f"{best['start']}\u2013{best['end']} ({best['minutes']}m) is free on "
                f"{best['day_count']} of the days examined. A window that reliable is worth claiming "
                f"for something regular before it fills in on its own.",
                f"{best['start']}\u2013{best['end']}",
                "Consider proposing a standing hold in this window for focused work. The tool only "
                "points at the pattern; it books nothing.",
                ", ".join(best["days"]))
    else:
        report.note("Fewer than three analyzable days were supplied, so the recurring-window scan "
                    "(CD006) did not run.")

    workdays = sum(1 for d in days if d["workday"] and not d["out_of_office"])
    report.sections = {
        "days": days,
        "proposals": sorted(proposals, key=lambda p: p["date"]),
        "recurring_windows": sorted(recurring_windows, key=lambda w: w["start"]),
    }
    report.summary = {
        "events": len(live),
        "days": len(days),
        "workdays": workdays,
        "out_of_office_days": sum(1 for d in days if d["out_of_office"]),
        "booked_minutes": total_booked,
        "available_minutes": total_capacity,
        "stranded_minutes": total_stranded,
        "fragmented_days": len(fragmented),
        "focus_minutes": focus_minutes,
        "min_usable_minutes": min_usable,
        "anonymized": anonymize,
    }
    report.note("This tool proposes shapes; it never moves, declines, or books anything. Every "
                "recommendation is an alternative to consider, not a change that was made.")
    report.note("A gap shorter than the usable minimum is counted as stranded, not free: it is open "
                "on a grid and too short to start work in.")
    report.note("A day is treated as fully unavailable only when an out-of-office event is all-day "
                "or spans the whole working window. A shorter out-of-office block removes only the "
                "hours it covers.")
    if unresolved_days:
        report.note("Unanswered invitations are counted as neither free nor busy, so the reported "
                    "fragmentation is a floor until they are resolved.")
    if anonymize:
        report.note("Subjects and identities are replaced with stable pseudonyms. The shape of each "
                    "day survives; the guest list does not.")
    else:
        report.note("This report contains meeting subjects. Pass --anonymize before sharing it with "
                    "anyone who should not see them.")
    report.decide_verdict()
    return report


def _extend(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--me", default="", help="your email address, to identify what you organized")
    parser.add_argument("--offset-minutes", type=int, default=0,
                        help="your UTC offset in minutes (default: 0, i.e. UTC)")
    parser.add_argument("--day-start", type=float, default=9.0, help="working day start hour (default: 9)")
    parser.add_argument("--day-end", type=float, default=17.0, help="working day end hour (default: 17)")
    parser.add_argument("--min-usable-minutes", type=int, default=DEFAULT_MIN_USABLE_MINUTES,
                        help=f"gaps shorter than this are stranded, not free (default: {DEFAULT_MIN_USABLE_MINUTES})")
    parser.add_argument("--focus-minutes", type=int, default=DEFAULT_FOCUS_MINUTES,
                        help=f"shortest block that counts as focus time (default: {DEFAULT_FOCUS_MINUTES})")
    parser.add_argument("--anonymize", action="store_true",
                        help="replace subjects and identities with stable pseudonyms")
    parser.add_argument("--zone-offset", action="append", default=[],
                        help='resolve a named zone, e.g. "Eastern Standard Time=-240" (repeatable)')


def main(argv: list[str] | None = None) -> int:
    return run(
        argv, skill=SKILL, title=TITLE,
        description="Find the days broken into unusable fragments and propose a consolidated shape.",
        analyze=analyze, extend=_extend,
    )


if __name__ == "__main__":
    raise SystemExit(main())
