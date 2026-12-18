import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/endpoints'
import type { ReportCell, ReportKind } from '@/api/types'
import { Button } from '@/components/Button'
import { Dialog } from '@/components/Dialog'
import { ErrorState, Loading } from '@/components/States'
import { TextField } from '@/components/Fields'
import { formatCount, formatDateTime, humanise, MASK } from '@/lib/format'
import { usePrefs } from '@/lib/prefs'
import { useToast } from '@/components/Toast'
import './reports.css'

const TITLES: Record<ReportKind, string> = {
  daily: 'Daily reconciliation report',
  'exception-ageing': 'Exception ageing report',
  'audit-compliance': 'Audit compliance report',
}

const CODES = /^(category|severity|chain)$/i

/** One figure of a report. What it is called decides how it reads: 0.9592 is a rate of 95.9%. */
function cell(name: string, value: ReportCell, maskAmounts: boolean): string {
  if (value === null) return '–'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') {
    if (/rate$/i.test(name)) return `${(value * 100).toFixed(1)}%`
    if (/(percent|%)$/i.test(name)) return `${value.toFixed(1)}%`
    return Number.isInteger(value) ? formatCount(value) : value.toFixed(1)
  }
  if (value.startsWith('₹') && maskAmounts) return MASK
  return CODES.test(name) ? humanise(value) : value
}

/** A report from the engine, drawn as plain text and tables. Nothing from it is ever parsed as HTML. */
export function ReportDialog({
  kind,
  date,
  onClose,
}: {
  kind: ReportKind | null
  date?: string
  onClose: () => void
}) {
  const toast = useToast()
  const { maskAmounts } = usePrefs()
  const [chosen, setChosen] = useState('')
  const day = chosen || date
  const query = useQuery({
    queryKey: ['report', kind, day],
    queryFn: () => api.report(kind as ReportKind, day),
    enabled: kind !== null,
  })
  const report = query.data

  const download = async () => {
    if (!kind) return
    try {
      const text = await api.reportCsv(kind, day)
      const url = URL.createObjectURL(new Blob([text], { type: 'text/csv' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `${kind}${kind === 'daily' && day ? `-${day}` : ''}.csv`
      link.click()
      URL.revokeObjectURL(url)
    } catch (error) {
      toast(error instanceof Error ? error.message : 'The download failed.', 'danger')
    }
  }

  return (
    <Dialog
      open={kind !== null}
      title={report?.title ?? (kind ? TITLES[kind] : 'Report')}
      onClose={onClose}
      wide
    >
      {kind === 'daily' && (
        <div className="report__day">
          <TextField
            label="Day"
            type="date"
            value={day ?? ''}
            onChange={(event) => setChosen(event.target.value)}
          />
        </div>
      )}
      {query.isPending && <Loading rows={6} label="Building the report" />}
      {query.isError && <ErrorState error={query.error} retry={() => void query.refetch()} />}
      {report && (
        <div className="report">
          <header className="report__head">
            <p className="panel__note">
              Generated {formatDateTime(report.generated_at, { full: true })} IST
            </p>
            {report.verdict && (
              <span className="report__verdict" data-verdict={report.verdict}>
                {report.verdict === 'PASS' ? 'Passed' : 'Failed'}
              </span>
            )}
          </header>
          <dl className="report__summary">
            {Object.entries(report.summary).map(([key, value]) => (
              <div key={key}>
                <dt>{humanise(key.replace(/_percent$/, ''))}</dt>
                <dd className="num">{cell(key, value, maskAmounts)}</dd>
              </div>
            ))}
          </dl>
          {report.tables.map((table) => (
            <section key={table.name}>
              <h3>{table.name}</h3>
              {table.rows.length === 0 ? (
                <p className="panel__note">Nothing to show.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        {table.columns.map((c) => (
                          <th key={c} scope="col">
                            {c}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {table.rows.map((row, i) => (
                        <tr key={i}>
                          {row.map((value, j) => (
                            <td
                              key={j}
                              className={typeof value === 'number' ? 'right num' : undefined}
                            >
                              {cell(table.columns[j] ?? '', value, maskAmounts)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ))}
          {report.notes.map((note) => (
            <p key={note} className="panel__note">
              {note}
            </p>
          ))}
          <div className="dialog__actions">
            <Button onClick={download}>Download CSV</Button>
          </div>
        </div>
      )}
    </Dialog>
  )
}
