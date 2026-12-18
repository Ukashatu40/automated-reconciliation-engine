import { Link } from 'react-router-dom'
import { useBanks, useExceptions } from '@/api/queries'
import type { BankPerformance, DashboardSummary, ExceptionListRow, SlaBucket } from '@/api/types'
import { TallyCount } from '@/charts/TallyCount'
import { SlaClock } from '@/components/Badges'
import { Money } from '@/components/Money'
import { Panel } from '@/components/Panel'
import { ErrorState, Loading } from '@/components/States'
import { exceptionName } from '@/lib/exceptions'
import { formatAssignee, formatCompactInr, formatCount, humanise, plural } from '@/lib/format'
import { usePrefs } from '@/lib/prefs'

const BUCKETS: { key: SlaBucket; label: string; tone?: 'danger' | 'warn' }[] = [
  { key: 'overdue', label: 'Past the deadline', tone: 'danger' },
  { key: 'next_4h', label: 'Due within 4 hours', tone: 'warn' },
  { key: 'next_24h', label: 'Due in 4 to 24 hours' },
  { key: 'later', label: 'Due after that' },
]

/** One sentence that says what the next hour is for. */
export function headline(s: DashboardSummary): string {
  const { overdue, next_4h: soon } = s.open_by_deadline
  if (s.unresolved_count === 0) return 'Every record is reconciled. Nothing is waiting.'
  if (overdue > 0 && soon > 0)
    return `${plural(overdue, 'exception is', 'exceptions are')} past the deadline, and ${formatCount(soon)} more ${soon === 1 ? 'is' : 'are'} due within 4 hours.`
  if (overdue > 0) return `${plural(overdue, 'exception is', 'exceptions are')} past the deadline.`
  if (soon > 0) return `${plural(soon, 'exception is', 'exceptions are')} due within 4 hours.`
  return `${plural(s.unresolved_count, 'exception is', 'exceptions are')} open. None is due within 4 hours.`
}

function NextRow({ row }: { row: ExceptionListRow }) {
  return (
    <li>
      <Link to={`/exceptions?q=${row.id}`} className="next__row">
        <SlaClock deadline={row.sla_deadline} breachedAt={row.sla_breached_at} />
        <span className="next__what">
          <strong>{humanise(row.category)}</strong>
          <span>
            {row.counterparty_name ?? exceptionName(row)}, {row.bank_code}
          </span>
        </span>
        <span className="next__value">
          <Money amount={row.financial_impact_amount} currency={row.financial_impact_currency} />
          <span>{formatAssignee(row.assigned_to)}</span>
        </span>
      </Link>
    </li>
  )
}

function NextDeadlines({ open }: { open: number }) {
  const next = useExceptions({ open_only: true, sort: 'deadline', limit: 6, offset: 0 })
  return (
    <Panel
      title="Next deadlines"
      id="next"
      actions={open > 0 && <Link to="/exceptions">All {formatCount(open)} open</Link>}
    >
      {next.isPending && <Loading rows={6} label="Loading the next deadlines" />}
      {next.isError && <ErrorState error={next.error} retry={() => void next.refetch()} />}
      {next.data?.items.length === 0 && <p className="panel__note">No open exceptions.</p>}
      <ul className="next">
        {next.data?.items.map((row) => (
          <NextRow key={row.id} row={row} />
        ))}
      </ul>
    </Panel>
  )
}

function nameList(banks: BankPerformance[]): string {
  const names = banks.map((b) => b.bank_name ?? b.bank_code)
  return names.length < 2
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}

function BanksToSettle() {
  const { maskAmounts } = usePrefs()
  const banks = useBanks()
  const all = banks.data?.banks ?? []
  const waiting = all
    .filter((b) => b.open_exception_count > 0)
    .sort((a, b) => b.open_value_inr_minor - a.open_value_inr_minor)
  const settled = all.filter((b) => b.open_exception_count === 0 && b.last_statement_day)
  const silent = all.filter((b) => b.open_exception_count === 0 && !b.last_statement_day)
  return (
    <Panel title="Banks not yet settled" id="unsettled" note="Value still open, largest first.">
      {banks.isPending && <Loading rows={5} label="Loading the banks" />}
      {banks.isError && <ErrorState error={banks.error} retry={() => void banks.refetch()} />}
      <ul className="unsettled">
        {waiting.map((b) => (
          <li key={b.bank_code}>
            <Link to={`/exceptions?bank_code=${b.bank_code}`}>{b.bank_name ?? b.bank_code}</Link>
            <span className="unsettled__count num">{formatCount(b.open_exception_count)} open</span>
            <strong className="num">
              {formatCompactInr(b.open_value_inr_minor / 100, maskAmounts)}
            </strong>
          </li>
        ))}
      </ul>
      {settled.length > 0 && (
        <p className="panel__note">
          {waiting.length === 0 ? 'Every bank is settled.' : `Settled: ${nameList(settled)}.`}
        </p>
      )}
      {silent.length > 0 && (
        <p className="panel__note">No statement received yet: {nameList(silent)}.</p>
      )}
    </Panel>
  )
}

/** The top of the overview: what needs doing, in the order it needs doing. */
export function Desk({ summary }: { summary: DashboardSummary }) {
  const { maskAmounts } = usePrefs()
  return (
    <section className="desk" aria-labelledby="desk-title">
      <div className="desk__head">
        <h2 id="desk-title" className="desk__title">
          {headline(summary)}
        </h2>
        {summary.unresolved_count > 0 && (
          <p className="desk__value">
            <strong className="num">
              {formatCompactInr(summary.open_value_inr_minor / 100, maskAmounts)}
            </strong>{' '}
            at risk in {plural(summary.unresolved_count, 'open exception')}
          </p>
        )}
      </div>
      <ul className="buckets">
        {BUCKETS.map((b) => {
          const count = summary.open_by_deadline[b.key]
          const tone = count > 0 ? b.tone : undefined
          return (
            <li key={b.key}>
              <Link to={`/exceptions?sla=${b.key}`} className="bucket" data-tone={tone}>
                <span className="bucket__count num">{formatCount(count)}</span>
                <span className="bucket__label">{b.label}</span>
                <TallyCount count={count} tone={tone} />
              </Link>
            </li>
          )
        })}
      </ul>
      <div className="split split--wide-left">
        <NextDeadlines open={summary.unresolved_count} />
        <BanksToSettle />
      </div>
    </section>
  )
}
