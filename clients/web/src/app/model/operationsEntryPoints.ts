import type { OperationsTimelineDTO } from "../../api/client.ts";

/** Distinct non-hub entry points and capacity facility names present on an operations timeline. */
export function operationsEntryPoints(timeline: OperationsTimelineDTO | null | undefined): string[] {
  const out = new Set<string>();
  for (const hub of timeline?.hubs ?? []) {
    for (const row of hub.rows) {
      if (row.group === "entry" && row.point && row.point.toUpperCase() !== hub.hub.toUpperCase()) {
        out.add(row.point);
      }
    }
    for (const booking of hub.capacity ?? []) {
      if (booking.facility_name) out.add(booking.facility_name);
    }
  }
  for (const booking of timeline?.unpaired_capacity ?? []) {
    if (booking.facility_name) out.add(booking.facility_name);
  }
  return [...out].sort();
}
