#!/usr/bin/env python3
"""Export visualization events from events.db to static/data/viz_events_bootstrap.json."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import DATABASE_PATH, VISUALIZATION_EVENT_COUNT
from database import EventDatabase


def main() -> None:
    db = EventDatabase(DATABASE_PATH)
    limit = VISUALIZATION_EVENT_COUNT

    events = []
    for event_id in range(limit):
        ev = db.get_event(event_id)
        if ev is None:
            break
        events.append(ev)

    statistics = []
    for event_id in range(len(events)):
        stats = db.get_statistics(event_id)
        if stats:
            statistics.append(stats)

    payload = {
        "version": 1,
        "event_count": len(events),
        "geometry": db.get_geometry(),
        "events": events,
        "statistics": statistics,
    }

    out = ROOT / "static" / "data" / "viz_events_bootstrap.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f)

    print(f"Wrote {len(events)} events to {out} ({out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
