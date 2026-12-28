import type { Snapshot } from './api'
import { MINUTE } from './time'

/**
 * How far to move a station's stack of one-minute snapshots, so that the
 * selected time is in the middle of the frame, which is three images high.
 * The answer is in heights of one image.
 */
export function columnShift(snapshots: Snapshot[], time: Date): number {
  for (const [i, snapshot] of snapshots.entries()) {
    const offset = (time.getTime() - new Date(snapshot.timestamp).getTime()) / MINUTE
    if (offset >= 0 && offset <= 1) return 1.5 - i - offset
  }
  return 0
}
