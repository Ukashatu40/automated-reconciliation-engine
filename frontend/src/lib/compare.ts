import type { Transaction } from '@/api/types'

export type Difference =
  | { field: 'amount'; by: number; currency: string }
  | { field: 'currency'; ledger: string; bank: string }
  | { field: 'direction' }
  | { field: 'reference'; characters: number | null; cut: boolean }
  | { field: 'date'; days: number }
  | { field: 'counterparty' }

const DAY_MS = 86_400_000

export const referenceOf = (t: Transaction) => t.normalised_reference ?? t.txn_id

/** Positions at which two references of the same length disagree; null if the lengths differ. */
export function differingPositions(a: string, b: string): Set<number> | null {
  if (a.length !== b.length) return null
  return new Set([...a].flatMap((ch, i) => (ch === b[i] ? [] : [i])))
}

/** What separates the two records, most telling first. A value one side never gave is not a
 *  difference: there is nothing to compare it with. */
export function differences(ledger: Transaction, bank: Transaction): Difference[] {
  const out: Difference[] = []
  if (ledger.currency !== bank.currency)
    out.push({ field: 'currency', ledger: ledger.currency, bank: bank.currency })
  else if (Number(ledger.amount) !== Number(bank.amount))
    out.push({
      field: 'amount',
      by: Math.abs(Number(ledger.amount) - Number(bank.amount)),
      currency: ledger.currency,
    })
  if (ledger.direction !== bank.direction) out.push({ field: 'direction' })
  const [a, b] = [referenceOf(ledger), referenceOf(bank)]
  if (a !== b)
    out.push({
      field: 'reference',
      characters: differingPositions(a, b)?.size ?? null,
      cut: a.startsWith(b) || b.startsWith(a),
    })
  if (ledger.txn_date !== bank.txn_date)
    out.push({
      field: 'date',
      days: Math.round(Math.abs(Date.parse(ledger.txn_date) - Date.parse(bank.txn_date)) / DAY_MS),
    })
  if (
    ledger.counterparty_name &&
    bank.counterparty_name &&
    ledger.counterparty_name !== bank.counterparty_name
  )
    out.push({ field: 'counterparty' })
  return out
}
