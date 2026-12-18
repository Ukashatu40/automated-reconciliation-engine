import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { MatchRow, Transaction } from '@/api/types'
import { Money } from '@/components/Money'
import { differingPositions, referenceOf } from '@/lib/compare'
import { formatDate, humanise } from '@/lib/format'
import './pair.css'

type Field = {
  label: string
  /** What is compared. Null means this side never gave it, which is not a difference. */
  value: (t: Transaction) => string | null
  show: (t: Transaction, other: Transaction | undefined) => ReactNode
}

/** A reference, with the characters that disagree marked when both have the same length. */
function Reference({ own, other }: { own: string; other: string | undefined }) {
  const positions = other && own !== other ? differingPositions(own, other) : null
  if (!positions) return <>{own}</>
  return <>{[...own].map((ch, i) => (positions.has(i) ? <mark key={i}>{ch}</mark> : ch))}</>
}

const DIRECTIONS: Record<string, string> = { CR: 'Credit', DR: 'Debit' }

const FIELDS: Field[] = [
  {
    label: 'Reference',
    value: referenceOf,
    show: (t, other) => (
      <Reference own={referenceOf(t)} other={other ? referenceOf(other) : undefined} />
    ),
  },
  {
    label: 'Amount',
    value: (t) => `${t.amount} ${t.currency}`,
    show: (t) => <Money amount={t.amount} currency={t.currency} />,
  },
  {
    label: 'Direction',
    value: (t) => t.direction,
    show: (t) => DIRECTIONS[t.direction] ?? t.direction,
  },
  { label: 'Date', value: (t) => t.txn_date, show: (t) => formatDate(t.txn_date) },
  {
    label: 'Counterparty',
    value: (t) => t.counterparty_name,
    show: (t) => t.counterparty_name,
  },
]

function Slip({
  side,
  txn,
  other,
}: {
  side: 'Ledger' | 'Bank'
  txn: Transaction | undefined
  other: Transaction | undefined
}) {
  if (!txn) {
    return (
      <div className="slip slip--empty">
        <h4>{side}</h4>
        <p>No record on this side.</p>
      </div>
    )
  }
  return (
    <div className="slip">
      <h4>
        {side}
        <span>
          {txn.format_type} line {txn.source_line_no ?? '–'}
        </span>
      </h4>
      <dl>
        {FIELDS.map((f) => {
          const own = f.value(txn)
          const theirs = other ? f.value(other) : null
          const differs = own !== null && theirs !== null && own !== theirs
          return (
            <div key={f.label} data-differs={differs || undefined}>
              <dt>{f.label}</dt>
              <dd className="num">
                {own === null ? <span className="slip__none">Not given</span> : f.show(txn, other)}
                {differs && <span className="sr-only"> (differs)</span>}
              </dd>
            </div>
          )
        })}
      </dl>
      {txn.narration && <p className="slip__narration">{txn.narration}</p>}
    </div>
  )
}

const percent = (confidence: string) => `${Math.round(Number(confidence) * 100)}%`

/** The ledger entry and the bank entry side by side, with a tally line between them. */
export function PairView({
  transactions,
  matches,
  caption = true,
}: {
  transactions: Transaction[]
  matches: MatchRow[]
  /** Off where the page already says how the two records stand. */
  caption?: boolean
}) {
  const internal = transactions.find((t) => t.source === 'INTERNAL')
  const external = transactions.find((t) => t.source === 'EXTERNAL')
  const rest = transactions.filter((t) => t !== internal && t !== external)
  const link = matches.find((m) => ['AUTO_MATCHED', 'CONFIRMED'].includes(m.status))
  const pending = matches.find((m) => m.status === 'PENDING_REVIEW')
  const linked = Boolean(link)

  return (
    <div className="pair">
      <div className="pair__slips">
        <Slip side="Ledger" txn={internal} other={external} />
        <svg className="pair__line" viewBox="0 0 80 60" aria-hidden="true" data-linked={linked}>
          <line x1="2" y1="30" x2="78" y2="30" />
          {linked ? (
            <line x1="30" y1="42" x2="50" y2="18" className="pair__strike" />
          ) : (
            <line x1="34" y1="30" x2="46" y2="30" className="pair__gap" />
          )}
        </svg>
        <Slip side="Bank" txn={external} other={internal} />
      </div>
      {caption && (
        <p className="pair__caption">
          {link
            ? `Matched (${humanise(link.match_type).toLowerCase()}, ${percent(link.confidence)} sure).`
            : pending
              ? `A proposed match, ${percent(pending.confidence)} sure, is waiting for a decision. `
              : 'These records are not matched to each other.'}
          {!link && pending && <Link to="/reviews">Decide in match review</Link>}
        </p>
      )}
      {rest.length > 0 && (
        <details className="pair__rest">
          <summary>{rest.length} more related records</summary>
          <ul>
            {rest.map((t) => (
              <li key={t.id}>
                <span>{humanise(t.source)}</span>
                <span className="num">{t.normalised_reference ?? t.txn_id}</span>
                <Money amount={t.amount} currency={t.currency} />
                <span>{formatDate(t.txn_date)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
