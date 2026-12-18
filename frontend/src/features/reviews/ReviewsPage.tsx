import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/api/endpoints'
import { useInvalidate, useMatches } from '@/api/queries'
import type { MatchWithRecords, Transaction } from '@/api/types'
import { useSession } from '@/auth/session'
import { Button } from '@/components/Button'
import { EngineText } from '@/components/EngineText'
import { TextField } from '@/components/Fields'
import { Money } from '@/components/Money'
import { Pager } from '@/components/Pager'
import { EmptyState, ErrorState, Loading } from '@/components/States'
import { useToast } from '@/components/Toast'
import { PairView } from '@/features/exceptions/PairView'
import { differences, referenceOf, type Difference } from '@/lib/compare'
import { humanise, plural } from '@/lib/format'
import { useUrlState } from '@/lib/useUrlState'
import './reviews.css'

const PAGE_SIZE = 10
const FIELD_ORDER = ['reference', 'amount', 'date', 'counterparty', 'direction', 'currency']
const WEAK = 0.5

function Scores({
  scores,
  missing,
}: {
  scores: Record<string, unknown>
  /** Fields one side never gave. They score zero, but they do not disagree. */
  missing: ReadonlySet<string>
}) {
  return (
    <ul className="scores" aria-label="How closely each field agreed">
      {FIELD_ORDER.filter((f) => f in scores).map((field) => {
        const value = Number(scores[field])
        if (missing.has(field))
          return (
            <li key={field} data-missing>
              <span>{humanise(field)}</span>
              <span>Given by one side only</span>
            </li>
          )
        return (
          <li key={field} data-weak={value < WEAK}>
            <span>{humanise(field)}</span>
            <span className="scores__track" aria-hidden="true">
              <i style={{ width: `${Math.round(value * 100)}%` }} />
            </span>
            <span className="num">{Math.round(value * 100)}%</span>
          </li>
        )
      })}
    </ul>
  )
}

function say(d: Difference): ReactNode {
  switch (d.field) {
    case 'amount':
      return (
        <>
          The amounts differ by <Money amount={d.by} currency={d.currency} />
        </>
      )
    case 'currency':
      return `The ledger has ${d.ledger} and the bank has ${d.bank}`
    case 'direction':
      return 'One side is a credit and the other a debit'
    case 'reference':
      if (d.cut) return 'One reference is cut short'
      return d.characters === null
        ? 'The references differ'
        : `The references differ in ${plural(d.characters, 'character')}`
    case 'date':
      return `The dates are ${plural(d.days, 'day')} apart`
    case 'counterparty':
      return 'The names differ'
  }
}

/** The question a reviewer has to answer, in one line. */
function WhatDiffers({ ledger, bank }: { ledger: Transaction | null; bank: Transaction | null }) {
  if (!ledger || !bank) return <>One of the records is no longer available</>
  const found = differences(ledger, bank)
  if (found.length === 0) return <>Nothing differs between the two records</>
  return (
    <>
      {found.map((d, i) => (
        <span key={d.field} className="review__difference">
          {say(d)}
          {i < found.length - 1 ? '. ' : ''}
        </span>
      ))}
    </>
  )
}

function ReviewItem({
  match,
  itemRef,
  onMove,
  onDecided,
}: {
  match: MatchWithRecords
  itemRef: (el: HTMLLIElement | null) => void
  onMove: (step: 1 | -1) => void
  onDecided: () => void
}) {
  const { can } = useSession()
  const toast = useToast()
  const invalidate = useInvalidate()
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const mayDecide = can('ANALYST')
  const titleId = `review-${match.id}`

  const settled = async (message: string) => {
    toast(message)
    onDecided()
    await invalidate('matches', 'summary', 'banks', 'exceptions', 'exception-context')
  }
  const fail = (error: unknown) =>
    toast(error instanceof Error ? error.message : 'That did not work.', 'danger')
  const confirm = useMutation({
    mutationFn: () => api.confirmMatch(match.id),
    onSuccess: () => settled('Match confirmed'),
    onError: fail,
  })
  const reject = useMutation({
    mutationFn: () => api.rejectMatch(match.id, reason.trim()),
    onSuccess: () => settled('Match rejected'),
    onError: fail,
  })
  const busy = confirm.isPending || reject.isPending

  // The letters work only while the pair itself has focus, never while typing a reason or
  // standing on a button, so nothing is decided by accident.
  const onKeyDown = (event: KeyboardEvent<HTMLLIElement>) => {
    if (event.target !== event.currentTarget) return
    if (event.ctrlKey || event.metaKey || event.altKey) return
    const key = event.key.toLowerCase()
    if (key === 'arrowdown' || key === 'arrowup') onMove(key === 'arrowdown' ? 1 : -1)
    else if (key === 'y' && mayDecide && !busy) confirm.mutate()
    else if (key === 'n' && mayDecide && !busy) setRejecting(true)
    else return
    event.preventDefault()
  }

  const records = [match.internal, match.external].filter((t): t is Transaction => t !== null)
  const missing = new Set(records.some((t) => !t.counterparty_name) ? ['counterparty'] : [])
  const payment = match.internal ? referenceOf(match.internal) : match.id.slice(0, 8)
  return (
    <li
      className="review"
      ref={itemRef}
      tabIndex={0}
      aria-labelledby={titleId}
      aria-keyshortcuts={mayDecide ? 'Y N ArrowDown ArrowUp' : 'ArrowDown ArrowUp'}
      onKeyDown={onKeyDown}
    >
      <h2 className="review__title" id={titleId}>
        <WhatDiffers ledger={match.internal} bank={match.external} />
      </h2>
      <div className="review__body">
        <PairView transactions={records} matches={[match]} caption={false} />
        <div className="review__side">
          <p className="review__conf num">
            {Math.round(Number(match.confidence) * 100)}%<span>sure it is one payment</span>
          </p>
          <Scores scores={match.field_scores} missing={missing} />
        </div>
      </div>
      <p className="review__why">
        <EngineText>{match.rationale}</EngineText>
      </p>
      {mayDecide &&
        (!rejecting ? (
          <div className="review__actions">
            <Button
              variant="primary"
              busy={confirm.isPending}
              disabled={busy}
              onClick={() => confirm.mutate()}
            >
              Same payment <span className="sr-only">as {payment}</span>
            </Button>
            <Button disabled={busy} onClick={() => setRejecting(true)}>
              Different payments <span className="sr-only">for {payment}</span>
            </Button>
          </div>
        ) : (
          <form
            className="review__reject"
            onSubmit={(event) => {
              event.preventDefault()
              reject.mutate()
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') setRejecting(false)
            }}
          >
            <TextField
              label="Why are they different?"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              required
              autoFocus
              maxLength={500}
              hint="Recorded in the audit trail. The pair is never proposed again."
            />
            <div className="review__actions">
              <Button type="submit" variant="danger" busy={reject.isPending}>
                Reject the match
              </Button>
              <Button variant="quiet" onClick={() => setRejecting(false)}>
                Cancel
              </Button>
            </div>
          </form>
        ))}
    </li>
  )
}

export function ReviewsPage() {
  const url = useUrlState(PAGE_SIZE)
  const { can } = useSession()
  const query = useMatches('PENDING_REVIEW', url.offset, PAGE_SIZE)
  const page = query.data
  const items = useRef<(HTMLLIElement | null)[]>([])
  const title = useRef<HTMLHeadingElement>(null)
  /** Where the decided pair stood: focus goes to the one that takes its place. */
  const decided = useRef<{ id: string; index: number } | null>(null)

  useEffect(() => {
    const last = decided.current
    if (!last || !page || page.items.some((m) => m.id === last.id)) return
    const next = items.current[Math.min(last.index, page.items.length - 1)]
    ;(next ?? title.current)?.focus()
    decided.current = null
  }, [page])

  return (
    <div className="page">
      <header className="page__head">
        <div>
          <h1 className="page__title" ref={title} tabIndex={-1}>
            Match review
          </h1>
          <p className="page__lede">
            Pairs the engine thinks are one payment but will not settle alone. What differs is
            marked in red.
          </p>
        </div>
        {can('ANALYST') && page && page.items.length > 0 && (
          <p className="keys">
            With a pair selected: <kbd>Y</kbd> same payment, <kbd>N</kbd> different, <kbd>↓</kbd>{' '}
            <kbd>↑</kbd> move
          </p>
        )}
      </header>
      {query.isPending && <Loading rows={6} label="Loading pairs for review" />}
      {query.isError && <ErrorState error={query.error} retry={() => void query.refetch()} />}
      {page && page.items.length === 0 && (
        <EmptyState
          title="Nothing waiting"
          hint="Every proposed match has been decided. New ones appear here after a run."
        />
      )}
      {page && page.items.length > 0 && (
        <>
          <ul className="reviews">
            {page.items.map((m, i) => (
              <ReviewItem
                key={m.id}
                match={m}
                itemRef={(el) => {
                  items.current[i] = el
                }}
                onMove={(step) => items.current[i + step]?.focus()}
                onDecided={() => {
                  decided.current = { id: m.id, index: i }
                }}
              />
            ))}
          </ul>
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
