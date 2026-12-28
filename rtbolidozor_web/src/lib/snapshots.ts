import type { Snapshot } from './api'
import { MINUTE } from './time'

// Snapshots are slightly longer than a minute, so a time just before the next one still belongs here
const LONGEST = 1.1

/**
 * How far to move a station's stack of one-minute snapshots, so that the
 * selected time is in the middle of the frame, which is three images high.
 * The answer is in heights of one image.
 */
export function columnShift(snapshots: Snapshot[], time: Date): number {
  for (const [i, snapshot] of snapshots.entries()) {
    const offset = (time.getTime() - new Date(snapshot.timestamp).getTime()) / MINUTE
    if (offset >= 0 && offset <= LONGEST) return 1.5 - i - Math.min(offset, 1)
  }
  return 0
}
