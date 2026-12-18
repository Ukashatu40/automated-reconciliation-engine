import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { api } from '@/api/endpoints'
import type { DashboardSummary, ExceptionListRow } from '@/api/types'
import { DiffView } from '@/features/audit/DiffView'
import { Desk, headline } from '@/features/overview/Desk'
import { ExceptionsPage } from '@/features/exceptions/ExceptionsPage'
import { ReportDialog } from '@/features/reports/ReportDialog'
import { EngineText } from '@/components/EngineText'
import { Money } from '@/components/Money'
import { renderApp } from '@/test/render'

let role = 'ANALYST'
vi.mock('@/auth/session', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useSession: () => ({
    me: { name: 'priya', role },
    can: (needed: string) =>
      ['VIEWER', 'ANALYST', 'ADMIN'].indexOf(role) >=
      ['VIEWER', 'ANALYST', 'ADMIN'].indexOf(needed),
  }),
}))
vi.mock('@/api/endpoints', () => ({
  api: {
    exceptions: vi.fn(),
    exception: vi.fn(),
    exceptionContext: vi.fn(),
    resolveException: vi.fn(),
    assignExceptions: vi.fn(),
    summary: vi.fn(),
    banks: vi.fn(),
    report: vi.fn(),
    reportCsv: vi.fn(),
  },
}))

const row = (overrides: Partial<ExceptionListRow> = {}): ExceptionListRow => ({
  id: '0147a622-9d7d-4db9-8c01-48c0b651a7ff',
  category: 'AMOUNT_MISMATCH',
  severity: 'CRITICAL',
  status: 'OPEN',
  assigned_tier: 2,
  assigned_to: 'queue:analyst',
  bank_code: 'HDFC',
  run_id: null,
  affected_records: {},
  financial_impact_amount: '4297883.7500',
  financial_impact_currency: 'INR',
  suggested_resolution: 'Compare the amounts.',
  rationale: 'Reference HDR0000029: amounts differ by 300 minor unit(s).',
  created_at: '2026-10-23T12:00:00Z',
  sla_deadline: '2026-10-23T14:00:00Z',
  sla_breached_at: null,
  resolved_at: null,
  resolved_by: null,
  resolution_details: null,
  reference: null,
  counterparty_name: null,
  ...overrides,
})

const summary = (overdue = 2, next_4h = 12, next_24h = 2, later = 1) =>
  ({
    unresolved_count: overdue + next_4h + next_24h + later,
    open_value_inr_minor: 111_100_000,
    open_by_deadline: { overdue, next_4h, next_24h, later },
  }) as DashboardSummary

const txn = (source: 'INTERNAL' | 'EXTERNAL', amount: string) => ({
  id: crypto.randomUUID(),
  source,
  bank_code: 'HDFC',
  format_type: 'CSV',
  source_line_no: 210,
  txn_id: 'HDR0000029',
  bank_ref: null,
  normalised_reference: 'HDR0000029',
  amount,
  currency: 'INR',
  direction: 'CR',
  is_reversal: false,
  txn_date: '2026-10-08',
  settlement_date: null,
  txn_timestamp_utc: '2026-10-08T06:30:00Z',
  counterparty_name: 'PRIME TEXTILES LLP',
  counterparty_account_masked: null,
  narration: null,
  match_status: 'UNMATCHED',
  ingestion_file_id: crypto.randomUUID(),
})

beforeEach(() => {
  role = 'ANALYST'
  vi.mocked(api.exceptions).mockReset()
  vi.mocked(api.summary).mockResolvedValue(summary())
  vi.mocked(api.exception).mockResolvedValue({ ...row(), events: [] })
  vi.mocked(api.exceptionContext).mockResolvedValue({
    transactions: [txn('INTERNAL', '4297880.75'), txn('EXTERNAL', '4297883.75')],
    matches: [],
  })
  localStorage.clear()
})

describe('ExceptionsPage', () => {
  it('lists exceptions with their SLA and impact', async () => {
    vi.mocked(api.exceptions).mockResolvedValue({ items: [row()], total: 1, limit: 25, offset: 0 })
    renderApp(<ExceptionsPage />)
    const table = await screen.findByRole('table', { name: 'Exceptions' })
    expect(within(table).getByText('Amount mismatch')).toBeInTheDocument()
    expect(within(table).getByText('₹42,97,883.75')).toBeInTheDocument()
    expect(within(table).getByText('Critical')).toBeInTheDocument()
    expect(within(table).getByText('Analyst queue')).toBeInTheDocument()
  })

  it('asks the engine for exactly what the filters and address say', async () => {
    vi.mocked(api.exceptions).mockResolvedValue({ items: [], total: 0, limit: 25, offset: 0 })
    renderApp(<ExceptionsPage />, {
      route: '/exceptions?category=FORMAT_ERROR&bank_code=HDFC&page=3',
    })
    await waitFor(() => expect(api.exceptions).toHaveBeenCalled())
    expect(vi.mocked(api.exceptions).mock.calls[0]![0]).toMatchObject({
      category: 'FORMAT_ERROR',
      bank_code: 'HDFC',
      limit: 25,
      offset: 50,
    })
    expect(await screen.findByText('Nothing matches those filters')).toBeInTheDocument()
  })

  it('shows the ledger and bank entry side by side and marks the field that differs', async () => {
    vi.mocked(api.exceptions).mockResolvedValue({ items: [row()], total: 1, limit: 25, offset: 0 })
    renderApp(<ExceptionsPage />)
    await userEvent.click(await screen.findByRole('button', { name: '0147a622' }))
    expect(await screen.findByRole('heading', { name: /^Ledger/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /^Bank/ })).toBeInTheDocument()
    const differing = document.querySelectorAll('[data-differs]')
    expect(differing).toHaveLength(2) // the same field, marked on both sides
    differing.forEach((el) => expect(el).toHaveTextContent('Amount'))
    expect(screen.getByText('These records are not matched to each other.')).toBeInTheDocument()
  })

  it('lets an analyst resolve, and sends what they wrote', async () => {
    vi.mocked(api.exceptions).mockResolvedValue({ items: [row()], total: 1, limit: 25, offset: 0 })
    vi.mocked(api.resolveException).mockResolvedValue(row({ status: 'RESOLVED' }))
    renderApp(<ExceptionsPage />)
    await userEvent.click(await screen.findByRole('button', { name: '0147a622' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Resolve' }))
    await userEvent.type(screen.getByLabelText(/What was done/), 'Corrected the ledger amount')
    await userEvent.click(screen.getByRole('button', { name: 'Save resolution' }))
    await waitFor(() =>
      expect(api.resolveException).toHaveBeenCalledWith('0147a622-9d7d-4db9-8c01-48c0b651a7ff', {
        resolution_details: 'Corrected the ledger amount',
        outcome: 'RESOLVED',
      }),
    )
  })

  it('offers a viewer no way to change anything', async () => {
    role = 'VIEWER'
    vi.mocked(api.exceptions).mockResolvedValue({ items: [row()], total: 1, limit: 25, offset: 0 })
    renderApp(<ExceptionsPage />)
    await userEvent.click(await screen.findByRole('button', { name: '0147a622' }))
    expect(await screen.findByText(/can read exceptions but not change them/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })

  it('warns an analyst that a senior-tier write-off needs an administrator', async () => {
    vi.mocked(api.exceptions).mockResolvedValue({
      items: [row({ assigned_tier: 4 })],
      total: 1,
      limit: 25,
      offset: 0,
    })
    renderApp(<ExceptionsPage />)
    await userEvent.click(await screen.findByRole('button', { name: '0147a622' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Resolve' }))
    expect(screen.getByText(/needs an administrator/)).toBeInTheDocument()
  })

  it('explains a failed load and offers another try', async () => {
    vi.mocked(api.exceptions).mockRejectedValue(new Error('boom'))
    renderApp(<ExceptionsPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('This could not be loaded')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})

describe('the exceptions list', () => {
  const list = (...items: ExceptionListRow[]) =>
    vi
      .mocked(api.exceptions)
      .mockResolvedValue({ items, total: items.length, limit: 25, offset: 0 })
  const asked = () => vi.mocked(api.exceptions).mock.lastCall![0]!

  it('opens on the work that is left, nearest deadline first', async () => {
    list(row())
    renderApp(<ExceptionsPage />)
    await screen.findByRole('table', { name: 'Exceptions' })
    expect(asked()).toMatchObject({ open_only: true, sort: 'deadline' })
    expect(screen.getByLabelText('Status')).toHaveDisplayValue('All open')
  })

  it('looks through closed exceptions too when searching, and says so', async () => {
    list(row({ reference: 'XKQDUHX8BKF6' }))
    renderApp(<ExceptionsPage />)
    await userEvent.type(await screen.findByLabelText('Find a payment'), 'XKQD{Enter}')
    await waitFor(() => expect(asked()).toMatchObject({ q: 'XKQD' }))
    expect(asked().open_only).toBeUndefined()
    expect(screen.getByLabelText('Status')).toHaveDisplayValue('Open and closed')
    // One hit is what the search was for, so it is already open.
    expect(await screen.findByRole('button', { name: 'XKQDUHX8BKF6' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('names what a search without hits was looking for', async () => {
    list()
    renderApp(<ExceptionsPage />, { route: '/exceptions?q=NOPE' })
    expect(await screen.findByText('No exception mentions “NOPE”')).toBeInTheDocument()
  })

  it('assigns the selected rows and keeps the refused ones selected, with the reason', async () => {
    const [a, b] = [
      row({ id: 'aaaaaaaa-1', reference: 'REFAAAA' }),
      row({ id: 'bbbbbbbb-2', reference: 'REFBBBB' }),
    ]
    list(a, b)
    vi.mocked(api.assignExceptions).mockResolvedValue({
      assigned: [a.id],
      refused: [{ exception_id: b.id, reason: 'It is already resolved.' }],
    })
    renderApp(<ExceptionsPage />)
    await userEvent.click(await screen.findByRole('checkbox', { name: /REFAAAA/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: /REFBBBB/ }))
    expect(screen.getByText('2 exceptions selected')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Assign to me' }))
    expect(api.assignExceptions).toHaveBeenCalledWith({
      exception_ids: [a.id, b.id],
      assignee: 'priya',
    })
    expect(await screen.findByText('1 exception selected')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /REFBBBB/ })).toBeChecked()
    expect(screen.getByText(/It is already resolved/)).toBeInTheDocument()
  })

  it('gives a viewer nothing to select', async () => {
    role = 'VIEWER'
    list(row())
    renderApp(<ExceptionsPage />)
    await screen.findByRole('table', { name: 'Exceptions' })
    expect(screen.queryByRole('checkbox')).toBeNull()
  })
})

describe('the overview headline', () => {
  it.each([
    [summary(2, 12), '2 exceptions are past the deadline, and 12 more are due within 4 hours.'],
    [summary(1, 1), '1 exception is past the deadline, and 1 more is due within 4 hours.'],
    [summary(0, 1), '1 exception is due within 4 hours.'],
    [summary(0, 0, 3, 0), '3 exceptions are open. None is due within 4 hours.'],
    [summary(0, 0, 0, 0), 'Every record is reconciled. Nothing is waiting.'],
  ])('says what the next hour is for', (s, text) => expect(headline(s)).toBe(text))

  it('links each deadline bucket to its exceptions and lists the unsettled banks', async () => {
    const bank = {
      bank_code: 'HDFC',
      bank_name: 'HDFC Bank',
      open_exception_count: 5,
      open_value_inr_minor: 14_900_000,
      last_statement_day: '2026-12-16',
    }
    const settled = { ...bank, bank_code: 'SBI', bank_name: 'State Bank', open_exception_count: 0 }
    vi.mocked(api.banks).mockResolvedValue({ banks: [settled, bank] } as never)
    vi.mocked(api.exceptions).mockResolvedValue({ items: [], total: 0, limit: 6, offset: 0 })
    renderApp(<Desk summary={summary()} />)
    expect(screen.getByRole('link', { name: /2 ?Past the deadline/ })).toHaveAttribute(
      'href',
      '/exceptions?sla=overdue',
    )
    expect(await screen.findByRole('link', { name: 'HDFC Bank' })).toBeInTheDocument()
    expect(screen.getByText('Settled: State Bank.')).toBeInTheDocument()
  })
})

describe('hide amounts', () => {
  it('reaches the amounts inside sentences the engine wrote', () => {
    localStorage.setItem('recon.mask', '1')
    renderApp(<EngineText>The amounts differ by INR 45,000.00 over 3 days.</EngineText>)
    expect(screen.getByText('The amounts differ by INR •••••• over 3 days.')).toBeInTheDocument()
  })
  it('replaces every money figure when the switch is on', () => {
    localStorage.setItem('recon.mask', '1')
    renderApp(<Money amount="4297883.75" />)
    expect(screen.queryByText(/42,97,883/)).toBeNull()
    expect(screen.getByText('••••••')).toBeInTheDocument()
  })
  it('shows them otherwise', () => {
    renderApp(<Money amount="4297883.75" />)
    expect(screen.getByText('₹42,97,883.75')).toBeInTheDocument()
  })
})

describe('DiffView', () => {
  it('shows leaves, not raw JSON, and collapses a long diff', async () => {
    const after = Object.fromEntries(
      Array.from({ length: 20 }, (_, i) => [`k${String(i).padStart(2, '0')}`, i]),
    )
    renderApp(<DiffView before={null} after={after} />)
    expect(screen.getAllByRole('row')).toHaveLength(13) // header + 12
    await userEvent.click(screen.getByRole('button', { name: 'Show all 20 changes' }))
    expect(screen.getAllByRole('row')).toHaveLength(21)
  })
  it('renders text that looks like markup as text', () => {
    renderApp(<DiffView before={{ note: 'a' }} after={{ note: '<img src=x onerror=alert(1)>' }} />)
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull()
  })
})

describe('ReportDialog', () => {
  beforeAll(() => {
    HTMLDialogElement.prototype.showModal ||= function showModal(this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
    HTMLDialogElement.prototype.close ||= function close(this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
  })
  it('draws a report from JSON and never parses it as HTML', async () => {
    vi.mocked(api.report).mockResolvedValue({
      kind: 'audit-compliance',
      title: 'Audit <b>Compliance</b>',
      generated_at: '2026-10-25T12:00:00Z',
      parameters: {},
      summary: { transactions: 1087, match_rate: 0.8749, open_value: '₹61,624.00' },
      tables: [{ name: 'Per bank', columns: ['Bank', 'Rate'], rows: [['HDFC', 0.8548]] }],
      verdict: 'FAIL',
      notes: [],
    })
    renderApp(<ReportDialog kind="audit-compliance" onClose={() => {}} />)
    expect(await screen.findByText('Audit <b>Compliance</b>')).toBeInTheDocument()
    expect(document.querySelector('.report b')).toBeNull()
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'HDFC' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '85.5%' })).toBeInTheDocument()
    expect(screen.getByText('1,087')).toBeInTheDocument()
    expect(screen.getByText('₹61,624.00')).toBeInTheDocument()
  })
  it('hides the amounts in a report when the switch is on', async () => {
    localStorage.setItem('recon.mask', '1')
    vi.mocked(api.report).mockResolvedValue({
      kind: 'daily',
      title: 'Daily Reconciliation Report, 2026-12-16',
      generated_at: '2026-12-17T12:00:00Z',
      parameters: {},
      summary: { carry_forward_value: '₹61,624.00' },
      tables: [{ name: 'Per bank', columns: ['Value'], rows: [['₹7,197.25']] }],
      verdict: null,
      notes: [],
    })
    renderApp(<ReportDialog kind="daily" date="2026-12-16" onClose={() => {}} />)
    expect(await screen.findAllByText('••••••')).toHaveLength(2)
    expect(screen.getByLabelText('Day')).toHaveValue('2026-12-16')
    expect(screen.queryByText(/₹/)).toBeNull()
  })
})
