import type { Transaction } from '@/api/types'
import { differences, differingPositions } from './compare'

const record = (overrides: Partial<Transaction> = {}) =>
  ({
    txn_id: 'XKQDUHX8BKF6',
    normalised_reference: 'XKQDUHX8BKF6',
    amount: '116289.75',
    currency: 'INR',
    direction: 'CR',
    txn_date: '2026-12-16',
    counterparty_name: 'Saffron Sweets LLP',
    ...overrides,
  }) as Transaction

describe('differences', () => {
  it('finds nothing between equal records, however the amount is written', () => {
    expect(differences(record(), record({ amount: '116289.7500' }))).toEqual([])
  })
  it('says by how much the amounts differ', () => {
    expect(differences(record(), record({ amount: '161289.75' }))).toEqual([
      { field: 'amount', by: 45000, currency: 'INR' },
    ])
  })
  it('compares currencies instead of amounts when the currencies differ', () => {
    const found = differences(record(), record({ amount: '1390.00', currency: 'USD' }))
    expect(found.map((d) => d.field)).toEqual(['currency'])
  })
  it('counts the characters that differ, and recognises a reference that was cut', () => {
    expect(differences(record(), record({ normalised_reference: 'XKQDUHX8BKF3' }))).toEqual([
      { field: 'reference', characters: 1, cut: false },
    ])
    expect(differences(record(), record({ normalised_reference: 'XKQDUHX' }))).toEqual([
      { field: 'reference', characters: null, cut: true },
    ])
  })
  it('counts the days between dates across a month end', () => {
    const found = differences(
      record({ txn_date: '2026-11-30' }),
      record({ txn_date: '2026-12-02' }),
    )
    expect(found).toEqual([{ field: 'date', days: 2 }])
  })
  it('does not call a name that one side never gave a difference', () => {
    expect(differences(record(), record({ counterparty_name: null }))).toEqual([])
  })
})

describe('differingPositions', () => {
  it('marks the positions, or nothing when the lengths differ', () => {
    expect(differingPositions('AB12', 'AB21')).toEqual(new Set([2, 3]))
    expect(differingPositions('AB12', 'AB1')).toBeNull()
  })
})
