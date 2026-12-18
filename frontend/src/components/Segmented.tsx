import type { ReactNode } from 'react'

export interface Segment<T extends string> {
  value: T
  label: ReactNode
}

/** One choice out of a few, all visible. Plain toggle buttons, so Tab and Space work as usual. */
export function Segmented<T extends string>({
  label,
  segments,
  value,
  onChange,
}: {
  label: string
  segments: readonly Segment<T>[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {segments.map((s) => (
        <button
          key={s.value}
          type="button"
          aria-pressed={s.value === value}
          onClick={() => onChange(s.value)}
        >
          {s.label}
        </button>
      ))}
    </div>
  )
}
