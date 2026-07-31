"""Tests for calendar-defrag.

Fragmentation is not load, and the cases that matter are the ones where a naive
"how many hours are booked" reading is confidently wrong: a day with only a few
hours booked that is nonetheless unusable because the free time is in fifteen-
minute slivers, a day that one meeting alone splits in half, and a day whose
shape is really the recurring series' fault. The engine proposes shapes and
moves nothing, so the tests also pin that it never claims to have.
"""

from __future__ import annotations

import json

import pytest

from scoutkit import render_html, render_markdown
from scoutkit.io import EvidenceError
from calendar_defrag import analyze

MONDAY = "2026-08-03"
TUESDAY = "2026-08-04"
WEDNESDAY = "2026-08-05"
THURSDAY = "2026-08-06"
SATURDAY = "2026-08-08"


class Args:
    def __init__(self, **kw):
        self.input = kw.pop("input")
        self.me = kw.pop("me", "me@example.test")
        self.offset_minutes = kw.pop("offset_minutes", 0)
        self.day_start = kw.pop("day_start", 9.0)
        self.day_end = kw.pop("day_end", 17.0)
        self.min_usable_minutes = kw.pop("min_usable_minutes", 30)
        self.focus_minutes = kw.pop("focus_minutes", 90)
        self.anonymize = kw.pop("anonymize", False)
        self.zone_offset = kw.pop("zone_offset", [])
        for k, v in kw.items():
            setattr(self, k, v)


def codes(report):
    return {f.code for f in report.findings}


def by_code(report, code):
    return next(f for f in report.findings if f.code == code)


def scattered_day(event, day=MONDAY):
    """Eight 45-minute meetings with 15-minute gaps: modest load, no usable time."""
    return [event(f"Sliver {i}", day=day, start=9 + i, end=9.75 + i) for i in range(8)]


# --- CD001 / CD002 / CD004: the fragmented day ------------------------------

def test_a_scattered_day_strands_most_of_its_free_time(event, calendar):
    report = analyze(Args(input=calendar(scattered_day(event))))
    assert "CD001" in codes(report)
    assert by_code(report, "CD001").severity == "high"


def test_a_scattered_day_has_no_focus_gap(event, calendar):
    report = analyze(Args(input=calendar(scattered_day(event))))
    assert "CD002" in codes(report)


def test_a_scattered_day_is_flagged_for_switching_cost(event, calendar):
    report = analyze(Args(input=calendar(scattered_day(event))))
    assert "CD004" in codes(report)


def test_a_day_with_one_long_gap_is_not_stranded(event, calendar):
    """A single meeting leaves one enormous block: nothing stranded, nothing to defrag."""
    report = analyze(Args(input=calendar([event("Solo", day=MONDAY, start=9, end=10)])))
    present = codes(report)
    assert "CD001" not in present
    assert "CD002" not in present
    assert "CD004" not in present


def test_a_generous_day_keeps_its_focus_block(event, calendar):
    path = calendar([event("Morning", day=MONDAY, start=9, end=10),
                     event("Late", day=MONDAY, start=16, end=17)])
    assert "CD002" not in codes(analyze(Args(input=path)))


# --- CD003: one meeting splitting a clear half ------------------------------

def test_a_single_interior_meeting_splits_a_half_day(event, calendar):
    path = calendar([event("Vendor call", day=MONDAY, start=10.25, end=11.75)])
    report = analyze(Args(input=path))
    assert "CD003" in codes(report)
    assert "Vendor call" in by_code(report, "CD003").detail


def test_a_meeting_at_the_edge_does_not_split_the_half(event, calendar):
    """A meeting flush against the start of the morning leaves one block, not two."""
    path = calendar([event("Early block", day=MONDAY, start=9.0, end=10.5)])
    assert "CD003" not in codes(analyze(Args(input=path)))


# --- CD005: the consolidation proposal --------------------------------------

def test_a_consolidatable_day_gets_a_proposed_shape(event, calendar):
    events = [event("A", day=MONDAY, start=9, end=10),
              event("B", day=MONDAY, start=11, end=12),
              event("C", day=MONDAY, start=13, end=14),
              event("D", day=MONDAY, start=15, end=16)]
    report = analyze(Args(input=calendar(events)))
    assert "CD005" in codes(report)
    assert report.sections["proposals"]
    assert "propos" in by_code(report, "CD005").recommendation.lower()


def test_a_day_that_already_has_a_block_is_not_asked_to_consolidate(event, calendar):
    path = calendar([event("A", day=MONDAY, start=9, end=10),
                     event("B", day=MONDAY, start=10, end=11)])
    assert "CD005" not in codes(analyze(Args(input=path)))


def test_the_report_says_it_moves_nothing(event, calendar):
    report = analyze(Args(input=calendar(scattered_day(event))))
    assert any("never moves" in n.lower() or "moves nothing" in n.lower() for n in report.notes)


# --- CD007: recurring vs one-off fragmentation ------------------------------

def test_recurring_fragmentation_is_called_out_separately(event, calendar):
    events = [event("Standup", day=MONDAY, start=9, end=10, series_id="s-standup"),
              event("Sync", day=MONDAY, start=11, end=12, series_id="s-sync"),
              event("Review", day=MONDAY, start=13, end=14, series_id="s-review"),
              event("Checkin", day=MONDAY, start=15, end=16, series_id="s-checkin")]
    report = analyze(Args(input=calendar(events)))
    assert "CD007" in codes(report)


def test_one_off_fragmentation_is_not_blamed_on_a_series(event, calendar):
    events = [event("A", day=MONDAY, start=9, end=10),
              event("B", day=MONDAY, start=11, end=12),
              event("C", day=MONDAY, start=13, end=14),
              event("D", day=MONDAY, start=15, end=16)]
    report = analyze(Args(input=calendar(events)))
    assert "CD002" in codes(report)          # it is fragmented
    assert "CD007" not in codes(report)      # but not by a series


# --- CD006: a recurring open window across days -----------------------------

def test_a_window_free_across_several_days_is_surfaced(event, calendar):
    events = []
    for day in (MONDAY, TUESDAY, WEDNESDAY):
        events.append(event("Morning", day=day, start=9, end=10))
        events.append(event("Evening", day=day, start=16, end=17))
    report = analyze(Args(input=calendar(events)))
    assert "CD006" in codes(report)


def test_the_cross_day_scan_needs_enough_days(event, calendar):
    events = [event("Morning", day=MONDAY, start=9, end=10),
              event("Morning2", day=TUESDAY, start=9, end=10)]
    report = analyze(Args(input=calendar(events)))
    assert "CD006" not in codes(report)
    assert any("CD006" in n for n in report.notes)


# --- CD008: unresolved invitations ------------------------------------------

def test_unresolved_invitations_make_the_shape_uncertain(event, calendar):
    path = calendar([event("Maybe", day=MONDAY, start=10, end=11, response="notResponded")])
    report = analyze(Args(input=path))
    assert "CD008" in codes(report)
    assert any("floor" in n.lower() for n in report.notes)


# --- the out-of-office rule -------------------------------------------------

def test_a_fully_oof_day_is_not_defragmented(event, calendar):
    path = calendar([
        event("Vacation", day=MONDAY, all_day=True, start=0, end=24, show_as="oof"),
        *scattered_day(event),
    ])
    report = analyze(Args(input=path))
    monday = next(d for d in report.sections["days"] if d["date"] == MONDAY)
    assert monday["out_of_office"] is True
    assert report.summary["available_minutes"] == 0
    assert "CD001" not in codes(report)
    assert "CD002" not in codes(report)


def test_a_partial_oof_block_only_removes_its_own_hours(event, calendar):
    path = calendar([
        event("Dentist", day=MONDAY, start=13, end=15, show_as="oof"),
        event("Standup", day=MONDAY, start=9, end=9.5),
    ])
    report = analyze(Args(input=path))
    monday = next(d for d in report.sections["days"] if d["date"] == MONDAY)
    assert monday["out_of_office"] is False
    assert monday["partial_oof_minutes"] == 120


def test_a_weekend_day_is_not_judged_as_a_workday(event, calendar):
    path = calendar(scattered_day(event, day=SATURDAY))
    report = analyze(Args(input=path))
    saturday = next(d for d in report.sections["days"] if d["date"] == SATURDAY)
    assert saturday["workday"] is False
    assert "CD002" not in codes(report)


# --- evidence and edges -----------------------------------------------------

def test_an_all_cancelled_export_says_so(event, calendar):
    path = calendar([event("Gone", day=MONDAY, start=10, end=11, cancelled=True)])
    report = analyze(Args(input=path))
    assert report.summary["days"] == 0
    assert any("cancelled" in n.lower() for n in report.notes)


def test_a_bad_working_window_is_refused(event, calendar):
    path = calendar([event("A", day=MONDAY, start=10, end=11)])
    with pytest.raises(EvidenceError):
        analyze(Args(input=path, day_start=17.0, day_end=9.0))


def test_an_unresolvable_zone_is_refused(write, event):
    raw = event("Meeting", day=MONDAY, start=10, end=11)
    raw["start"] = {"dateTime": "2026-08-03T10:00:00", "timeZone": "Eastern Standard Time"}
    raw["end"] = {"dateTime": "2026-08-03T11:00:00", "timeZone": "Eastern Standard Time"}
    path = write("cal.json", json.dumps({"events": [raw]}))
    with pytest.raises(EvidenceError):
        analyze(Args(input=str(path)))


def test_a_supplied_zone_offset_is_used(write, event):
    raw = event("Meeting", day=MONDAY, start=10, end=11)
    raw["start"] = {"dateTime": "2026-08-03T10:00:00", "timeZone": "Eastern Standard Time"}
    raw["end"] = {"dateTime": "2026-08-03T11:00:00", "timeZone": "Eastern Standard Time"}
    path = write("cal.json", json.dumps({"events": [raw]}))
    report = analyze(Args(input=str(path), zone_offset=["Eastern Standard Time=-240"]))
    assert report.summary["events"] == 1


# --- privacy ----------------------------------------------------------------

def test_anonymize_removes_subjects_and_addresses_from_every_artifact(event, calendar):
    path = calendar([event("Acquisition of Contoso", day=MONDAY, start=10.25, end=11.75,
                           organizer="ceo@example.test")])
    report = analyze(Args(input=path, anonymize=True))
    artifacts = [
        json.dumps(report.to_dict()),
        render_markdown(report, title="t"),
        render_html(report, title="t"),
    ]
    for body in artifacts:
        assert "Acquisition of Contoso" not in body
        assert "ceo@example.test" not in body
    assert report.summary["anonymized"] is True


def test_without_anonymize_the_report_warns_before_sharing(event, calendar):
    report = analyze(Args(input=calendar([event("Sensitive", day=MONDAY, start=10, end=11)])))
    assert any("--anonymize" in n for n in report.notes)


# --- reproducibility and the bundled template -------------------------------

def test_report_is_reproducible(event, calendar):
    path = calendar([*scattered_day(event),
                     event("Maybe", day=TUESDAY, start=10, end=11, response="notResponded")])
    assert analyze(Args(input=path)).to_dict() == analyze(Args(input=path)).to_dict()


def test_the_bundled_template_runs(template):
    report = analyze(Args(input=str(template("calendar-defrag", "week.example.json"))))
    present = codes(report)
    for code in ("CD001", "CD002", "CD003", "CD005", "CD006", "CD007", "CD008"):
        assert code in present, code
    assert report.summary["days"] >= 5
    assert report.verdict == "review"
