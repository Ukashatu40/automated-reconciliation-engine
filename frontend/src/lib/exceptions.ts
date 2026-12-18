import type { ExceptionListRow } from '@/api/types'

/** What to call an exception: its payment's reference, the line that could not be read, or,
 *  with neither, the start of its id. */
export function exceptionName(row: ExceptionListRow): string {
  if (row.reference) return row.reference
  const lines = row.affected_records.line_numbers
  if (Array.isArray(lines) && lines.length > 0) return `Line ${lines.join(', ')}`
  return row.id.slice(0, 8)
}
