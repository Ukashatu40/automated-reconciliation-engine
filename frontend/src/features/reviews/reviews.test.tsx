import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { api } from '@/api/endpoints'
import type { MatchWithRecords, Transaction } from '@/api/types'
import { renderApp } from '@/test/render'
import { ReviewsPage } from './ReviewsPage'

let role = 'ANALYST'
vi.mock('@/auth/session', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useSession: () => ({
    me: { name: 'priya', role },
    can: (needed: string) => needed === 'VIEWER' || role === 'ANALYST',
  }),
}))
vi.mock('@/api/endpoints', () => ({
  api: { matches: vi.fn(), confirmMatch: vi.fn(), rejectMatch: vi.fn() },
}))

const side = (source: 'INTERNAL' | 'EXTERNAL', ref: string, amount: string) =>
  ({
    id: `${source}-${ref}`,
    source,
    bank_code: 'HDFC',
    format_type: 'CSV',
    source_line_no: 4,
    txn_id: ref,
    normalised_reference: ref,
    amount,
    currency: 'INR',
    direction: 'CR',
    txn_date: '2026-12-16',
    counterparty_name: source === 'INTERNAL' ? 'Harbour Optics Traders' : null,
    narration: null,
  }) as Transaction

const pair = (ref: string, bankAmount = '1200.00') =>
  ({
    id: `match-${ref}`,
    status: 'PENDING_REVIEW',
    confidence: '0.7500',
    field_scores: { reference: 1, amount: 0, counterparty: 0 },
    rationale: 'Confidence 0.750 is between 0.6 and 0.85, so a person decides.',
    internal: side('INTERNAL', ref, '1000.00'),
    external: side('EXTERNAL', ref, bankAmount),
  }) as unknown as MatchWithRecords

const FIRST = pair('AAAA11112222')
const SECOND = pair('BBBB33334444', '1500.00')
const serve = (...items: MatchWithRecords[]) =>
  vi.mocked(api.matches).mockResolvedValue({ items, total: items.length, limit: 10, offset: 0 })

beforeEach(() => {
  role = 'ANALYST'
  vi.clearAllMocks()
  vi.mocked(api.confirmMatch).mockResolvedValue({} as never)
  vi.mocked(api.rejectMatch).mockResolvedValue({} as never)
  localStorage.clear()
})

const pairs = () => screen.findAllByRole('listitem', { name: /The amounts differ by/ })

describe('ReviewsPage', () => {
  it('puts the difference in the title and both records under it', async () => {
    serve(FIRST)
    renderApp(<ReviewsPage />)
    const [item] = await pairs()
    expect(item).toHaveAccessibleName('The amounts differ by ₹200.00')
    expect(within(item!).getByText('₹1,000.00')).toBeInTheDocument()
    expect(within(item!).getByText('₹1,200.00')).toBeInTheDocument()
    expect(within(item!).getByText('Given by one side only')).toBeInTheDocument()
  })

  it('gives each decision button a name that says which payment it decides', async () => {
    serve(FIRST, SECOND)
    renderApp(<ReviewsPage />)
    expect(
      await screen.findByRole('button', { name: 'Same payment as AAAA11112222' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Different payments for BBBB33334444' }),
    ).toBeInTheDocument()
  })

  it('confirms with Y and moves to the pair that takes its place', async () => {
    serve(FIRST, SECOND)
    renderApp(<ReviewsPage />)
    const [first] = await pairs()
    first!.focus()
    serve(SECOND)
    await userEvent.keyboard('y')
    expect(api.confirmMatch).toHaveBeenCalledWith('match-AAAA11112222')
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Same/ })).toHaveLength(1))
    await waitFor(() =>
      expect(document.activeElement).toHaveAccessibleName('The amounts differ by ₹500.00'),
    )
  })

  it('asks for a reason on N, and typing it decides nothing', async () => {
    serve(FIRST)
    renderApp(<ReviewsPage />)
    const [first] = await pairs()
    first!.focus()
    await userEvent.keyboard('n')
    await userEvent.type(screen.getByLabelText(/Why are they different/), 'yes, two invoices')
    expect(api.confirmMatch).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Reject the match' }))
    expect(api.rejectMatch).toHaveBeenCalledWith('match-AAAA11112222', 'yes, two invoices')
  })

  it('moves between pairs with the arrow keys', async () => {
    serve(FIRST, SECOND)
    renderApp(<ReviewsPage />)
    const [first, second] = await pairs()
    first!.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(second).toHaveFocus()
    await userEvent.keyboard('{ArrowUp}')
    expect(first).toHaveFocus()
  })

  it('ignores the decision keys of someone who may only read', async () => {
    role = 'VIEWER'
    serve(FIRST)
    renderApp(<ReviewsPage />)
    const [first] = await pairs()
    first!.focus()
    await userEvent.keyboard('yn')
    expect(api.confirmMatch).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Same payment/ })).toBeNull()
  })

  it('says so when nothing is waiting', async () => {
    serve()
    renderApp(<ReviewsPage />)
    expect(await screen.findByText('Nothing waiting')).toBeInTheDocument()
  })
})
