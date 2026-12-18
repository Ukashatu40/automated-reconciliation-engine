import { Fragment, useState } from 'react'
import { useExceptions, useSummary } from '@/api/queries'
import { useSession } from '@/auth/session'
import type {
  ExceptionCategory,
  ExceptionFilters,
  ExceptionSeverity,
  ExceptionStatus,
  SlaBucket,
  SortOrder,
} from '@/api/types'
import { SlaClock, Severity, StatusChip } from '@/components/Badges'
import { Button } from '@/components/Button'
import { SelectField } from '@/components/Fields'
import { Money } from '@/components/Money'
import { Pager } from '@/components/Pager'
import { SearchField } from '@/components/SearchField'
import { Segmented } from '@/components/Segmented'
import { EmptyState, ErrorState, Loading } from '@/components/States'
import { exceptionName } from '@/lib/exceptions'
import { formatAssignee, formatCount, humanise, plural } from '@/lib/format'
import { useUrlState } from '@/lib/useUrlState'
import { AssignBar } from './AssignBar'
import { ExceptionDetail } from './ExceptionDetail'
import './list.css'

const PAGE_SIZE = 25

const STATUSES: ExceptionStatus[] = [
  'OPEN',
  'IN_REVIEW',
  'ESCALATED',
  'REOPENED',
  'RESOLVED',
  'WRITTEN_OFF',
]
const SEVERITIES: ExceptionSeverity[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']
const CATEGORIES: ExceptionCategory[] = [
  'MISSING_INTERNAL',
  'MISSING_EXTERNAL',
  'AMOUNT_MISMATCH',
  'DUPLICATE_INTERNAL',
  'DUPLICATE_EXTERNAL',
  'DATE_MISMATCH',
  'CURRENCY_MISMATCH',
  'DIRECTION_REVERSAL',
  'PARTIAL_MATCH',
  'NETTED_SETTLEMENT',
  'FEE_DEDUCTION',
  'FX_VARIANCE',
  'STALE_TRANSACTION',
  'FORMAT_ERROR',
  'REFERENCE_TRUNCATED',
  'TIMEZONE_OFFSET',
  'REVERSAL_PENDING',
  'REGULATORY_HOLD',
  'SETTLEMENT_DELAY',
]
const BANKS = ['AXIS', 'HDFC', 'ICICI', 'INDB', 'KOTAK', 'SBI', 'YESB']
const DESKS = [
  { value: '1', label: 'Automatic' },
  { value: '2', label: 'Analysts' },
  { value: '3', label: 'Senior operations' },
  { value: '4', label: 'Compliance' },
]
const SORTS: { value: SortOrder; label: string }[] = [
  { value: 'deadline', label: 'Nearest deadline' },
  { value: 'value', label: 'Largest value' },
  { value: 'newest', label: 'Newest first' },
]
const BUCKETS: { value: SlaBucket; label: string }[] = [
  { value: 'overdue', label: 'Past deadline' },
  { value: 'next_4h', label: 'Within 4 hours' },
  { value: 'next_24h', label: '4 to 24 hours' },
  { value: 'later', label: 'After that' },
]
/** What the filters can be, besides the page number. */
const FILTER_KEYS = ['q', 'sla', 'status', 'category', 'severity', 'bank_code', 'tier'] as const
const options = (values: readonly string[]) => values.map((v) => ({ value: v, label: humanise(v) }))

function statusFilter(value: string): Pick<ExceptionFilters, 'status' | 'open_only'> {
  if (value === 'ALL') return {}
  return value === 'ALL_OPEN' ? { open_only: true } : { status: value as ExceptionStatus }
}

export function ExceptionsPage() {
  const url = useUrlState(PAGE_SIZE)
  const { can } = useSession()
  const summary = useSummary()
  const [toggled, setToggled] = useState<{ id: string; open: boolean } | null>(null)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const mayAssign = can('ANALYST')

  const search = url.get('q')
  const sla = url.get('sla') as SlaBucket | ''
  // The list opens on the work that is left. A search is for one payment, so it looks through
  // the closed exceptions too.
  const usualStatus = search ? 'ALL' : 'ALL_OPEN'
  const status = url.get('status') || usualStatus
  const filters: ExceptionFilters = {
    ...statusFilter(status),
    q: search || undefined,
    sla: sla || undefined,
    category: (url.get('category') || undefined) as ExceptionCategory | undefined,
    severity: (url.get('severity') || undefined) as ExceptionSeverity | undefined,
    bank_code: url.get('bank_code') || undefined,
    tier: url.get('tier') ? Number(url.get('tier')) : undefined,
    sort: (url.get('sort') || 'deadline') as SortOrder,
    limit: PAGE_SIZE,
    offset: url.offset,
  }
  const query = useExceptions(filters)
  const page = query.data
  const filtered =
    status !== usualStatus || FILTER_KEYS.some((key) => key !== 'status' && url.get(key))
  const clear = () => url.set(Object.fromEntries(FILTER_KEYS.map((key) => [key, ''])))

  const buckets = summary.data?.open_by_deadline
  const ids = page?.items.map((row) => row.id) ?? []
  const allSelected = ids.length > 0 && ids.every((id) => selected.has(id))
  const toggle = (id: string) => {
    const next = new Set(selected)
    if (!next.delete(id)) next.add(id)
    setSelected(next)
  }
  // Searching down to one exception opens it: that is what the search was for.
  const isOpen = (id: string) =>
    toggled?.id === id ? toggled.open : toggled === null && Boolean(search) && page?.total === 1

  return (
    <div className="page">
      <header className="page__head">
        <div>
          <h1 className="page__title">Exceptions</h1>
          <p className="page__lede">
            Everything that did not reconcile on its own. Open a row to compare the two records and
            act on it.
          </p>
        </div>
      </header>

      <div className="filters">
        <div className="filters__main">
          <SearchField
            label="Find a payment"
            placeholder="Reference, or part of it"
            value={search}
            onSearch={(q) => {
              setToggled(null)
              url.set({ q })
            }}
          />
          <Segmented
            label="Time left"
            value={sla}
            onChange={(value) => url.set({ sla: value })}
            segments={[
              { value: '', label: 'Any deadline' },
              ...BUCKETS.map((b) => ({
                value: b.value,
                label: (
                  <>
                    {b.label}
                    {buckets && <span className="num"> {formatCount(buckets[b.value])}</span>}
                  </>
                ),
              })),
            ]}
          />
        </div>
        <div className="toolbar" role="group" aria-label="Filter exceptions">
          <SelectField
            label="Status"
            value={status}
            onChange={(v) => url.set({ status: v === usualStatus ? '' : v })}
            allLabel={null}
            options={[
              { value: 'ALL_OPEN', label: 'All open' },
              ...options(STATUSES),
              { value: 'ALL', label: 'Open and closed' },
            ]}
          />
          <SelectField
            label="Category"
            value={url.get('category')}
            onChange={(v) => url.set({ category: v })}
            options={options(CATEGORIES)}
          />
          <SelectField
            label="Severity"
            value={url.get('severity')}
            onChange={(v) => url.set({ severity: v })}
            options={options(SEVERITIES)}
          />
          <SelectField
            label="Bank"
            value={url.get('bank_code')}
            onChange={(v) => url.set({ bank_code: v })}
            options={BANKS.map((b) => ({ value: b, label: b }))}
          />
          <SelectField
            label="Desk"
            value={url.get('tier')}
            onChange={(v) => url.set({ tier: v })}
            options={DESKS}
          />
          <SelectField
            label="Order"
            value={filters.sort ?? 'deadline'}
            onChange={(v) => url.set({ sort: v === 'deadline' ? '' : v })}
            allLabel={null}
            options={SORTS}
          />
          {filtered && (
            <Button variant="quiet" onClick={clear}>
              Clear filters
            </Button>
          )}
        </div>
      </div>

      {query.isPending && <Loading rows={10} label="Loading exceptions" />}
      {query.isError && <ErrorState error={query.error} retry={() => void query.refetch()} />}
      {page && page.items.length === 0 && (
        <EmptyState
          title={
            search
              ? `No exception mentions “${search}”`
              : filtered
                ? 'Nothing matches those filters'
                : 'No open exceptions'
          }
          hint={
            search
              ? 'A payment that reconciled has no exception. Check the reference, or clear the search.'
              : filtered
                ? 'Clear a filter to widen the list.'
                : 'Every record reconciled. Closed exceptions are under the status “Open and closed”.'
          }
          action={
            filtered && (
              <Button size="small" onClick={clear}>
                Clear filters
              </Button>
            )
          }
        />
      )}
      {page && page.items.length > 0 && (
        <>
          <p className="sr-only" role="status">
            {plural(page.total, 'exception')} found
          </p>
          {mayAssign && selected.size > 0 && (
            <AssignBar selected={selected} onSelected={setSelected} />
          )}
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Exceptions</caption>
              <thead>
                <tr>
                  {mayAssign && (
                    <th scope="col" className="pick">
                      <input
                        type="checkbox"
                        aria-label="Select every exception on this page"
                        checked={allSelected}
                        onChange={() => setSelected(allSelected ? new Set() : new Set(ids))}
                      />
                    </th>
                  )}
                  <th scope="col">Payment</th>
                  <th scope="col" className="wide-only">
                    Problem
                  </th>
                  <th scope="col" className="wide-only">
                    Severity
                  </th>
                  <th scope="col" className="right">
                    Value<span className="narrow-only"> and deadline</span>
                  </th>
                  <th scope="col" className="wide-only">
                    Bank
                  </th>
                  <th scope="col" className="wide-only">
                    Deadline
                  </th>
                  <th scope="col" className="wide-only">
                    Held by
                  </th>
                  <th scope="col" className="wide-only">
                    Status
                  </th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((row) => {
                  const open = isOpen(row.id)
                  const name = exceptionName(row)
                  return (
                    <Fragment key={row.id}>
                      <tr data-open={open}>
                        {mayAssign && (
                          <td className="pick">
                            <input
                              type="checkbox"
                              aria-label={`Select ${name}`}
                              checked={selected.has(row.id)}
                              onChange={() => toggle(row.id)}
                            />
                          </td>
                        )}
                        <td>
                          <button
                            type="button"
                            className="row-toggle mono"
                            aria-expanded={open}
                            aria-controls={`detail-${row.id}`}
                            onClick={() => setToggled({ id: row.id, open: !open })}
                          >
                            {name}
                          </button>
                          <span className="row-who">{row.counterparty_name}</span>
                          <span className="row-who narrow-only">
                            {humanise(row.category)}, {row.bank_code}
                          </span>
                        </td>
                        <td className="wide-only">{humanise(row.category)}</td>
                        <td className="wide-only">
                          <Severity level={row.severity} />
                        </td>
                        <td className="right">
                          <Money
                            amount={row.financial_impact_amount}
                            currency={row.financial_impact_currency}
                          />
                          <span className="row-who narrow-only">
                            <SlaClock
                              deadline={row.sla_deadline}
                              resolvedAt={row.resolved_at}
                              breachedAt={row.sla_breached_at}
                            />
                          </span>
                        </td>
                        <td className="wide-only">{row.bank_code}</td>
                        <td className="wide-only">
                          <SlaClock
                            deadline={row.sla_deadline}
                            resolvedAt={row.resolved_at}
                            breachedAt={row.sla_breached_at}
                          />
                        </td>
                        <td className="wide-only">{formatAssignee(row.assigned_to)}</td>
                        <td className="wide-only">
                          <StatusChip status={row.status} />
                        </td>
                      </tr>
                      {open && (
                        <tr className="detail-row" id={`detail-${row.id}`}>
                          <td colSpan={mayAssign ? 9 : 8}>
                            <ExceptionDetail row={row} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
          <Pager
            total={page.total}
            limit={PAGE_SIZE}
            offset={url.offset}
            onChange={url.setOffset}
          />
        </>
      )}
    </div>
  )
}
