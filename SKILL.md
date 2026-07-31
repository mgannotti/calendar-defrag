---
name: calendar-defrag
description: >-
  Find the days broken into unusable fragments and propose a consolidated shape.
  Trigger phrases: "defrag my calendar", "my week is too choppy", "I have no
  time to think", "consolidate my meetings", "why is my day so fragmented",
  "find my focus time", "my calendar is death by a thousand meetings".
---

# Calendar Defrag

A day with four hours booked can be completely unusable, and a day with six can
be fine. The difference is not the total — it is the size of what is left. Four
one-hour meetings scattered from 9 to 5 leave nothing you can think in; the same
four stacked together leave an afternoon. A calendar grid hides this, because
twenty free minutes between two meetings looks identical to twenty minutes at the
end of a clear block, and only one of them is worth anything.

This skill measures **fragmentation, not load**. For each day it computes the
free gaps, the size of each, and how much free time is stranded in pieces too
short to start work in — then it proposes a consolidated shape that would give
those minutes back as one block.

It proposes only. Every recommendation here is an alternative shape to consider,
never a report that a meeting was moved. The engine cannot move, decline, or book
anything.

## Inputs

- **An exported calendar (JSON).** The events come from `workiq_list_events`
  written to a file — the engine never fetches them itself, and never reaches a
  tenant. A bare list, or an object wrapping the list under `events` / `value` /
  `items`, is accepted. Times must carry an ISO offset or a `{ "dateTime", "timeZone": "UTC" }`
  pair; any other named zone needs `--zone-offset` (see Limits).
- A bundled example lives at `templates/week.example.json` — a fabricated week
  with fragmentation planted in it, safe to run first.

## How to run it

```
python scripts/calendar_defrag.py \
  --input path/to/calendar.json --outdir out/cd
```

Useful flags:

- `--min-usable-minutes 30` — a free gap shorter than this is counted as
  stranded, not free (default 30).
- `--focus-minutes 90` — the shortest block that counts as real focus time
  (default 90).
- `--offset-minutes -240` — your UTC offset, so days are bucketed in your local
  time, not UTC.
- `--day-start 9 --day-end 17` — the working window each day is measured against.
- `--anonymize` — replace every subject with a stable pseudonym before sharing.
- `--zone-offset "Eastern Standard Time=-240"` — resolve a named Windows zone
  (repeatable).

Artifacts are written as `calendar-defrag.json`, `.md`, and a self-contained
`.html`.

## What it detects

| Code | Severity | What it means |
| --- | --- | --- |
| `CD001` | HIGH | Most of the day's free time is stranded in gaps too short to use. |
| `CD002` | HIGH | No gap on the day reaches `--focus-minutes` — nothing deep can happen. |
| `CD003` | MEDIUM | A single named meeting is splitting an otherwise clear morning or afternoon — the highest-value move. |
| `CD004` | MEDIUM | The day is chopped into many short gaps (`--min-usable-minutes`), a switching-cost problem. |
| `CD005` | MEDIUM | The day's meetings could consolidate into one block; the proposed shape is shown. |
| `CD006` | LOW | A usable window keeps going unclaimed across several days — a pattern worth holding. |
| `CD007` | MEDIUM | The fragmentation is mostly caused by *recurring* series, so the durable fix is editing the series, not the day. |
| `CD008` | LOW | Unresolved invitations make the day's real shape uncertain. |

## Limits — state these when you report

- **It reads only the days present in the export.** A window that looks reliably
  free (CD006) is only reliable across the days you exported; a day you left out
  may fill it. The cross-day scan does not run at all with fewer than three
  analyzable days, and says so in the notes.
- **Unanswered invitations are neither free nor busy.** They are excluded from
  the busy calculation, so every fragmentation figure is a *floor*: accepting an
  open invitation can split a block you were counting on. When any exist, the
  report states this and CD008 lists the affected days.
- **A day is only fully unavailable when out-of-office is all-day or spans the
  whole window.** A shorter out-of-office block removes only the hours it covers —
  the afternoon, not the day.
- **The proposed shapes are geometric, not political.** CD005 stacks meetings to
  show what contiguity would buy; it does not know which meetings can actually
  move, who owns them, or what depends on their order. Treat every proposal as a
  starting point for a human decision.
- **Time zones are never guessed.** A calendar exported in a named Windows zone
  is refused until you supply the offset with `--zone-offset`, because guessing
  would move every event by hours — and by a different number across a
  daylight-saving boundary.

## Guardrails

This skill changes nothing. It does not move, decline, accept, book, or cancel a
single event, and it never reaches your tenant or mailbox — it reads one exported
file and writes three artifacts. Every suggestion is a **proposal**: a shape your
week *could* take, shown so you can decide, not an action taken on your behalf.
Run it as many times as you like; the calendar it describes is never touched.
