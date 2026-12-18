const QUEUES = [
  { value: 'queue:analyst', label: 'Analyst queue' },
  { value: 'queue:senior-ops', label: 'Senior operations queue' },
  { value: 'queue:compliance', label: 'Compliance queue' },
]

/** Suggestions for an "Assign to" field: the queues. A person's name is typed. */
export function AssigneeOptions({ id }: { id: string }) {
  return (
    <datalist id={id}>
      {QUEUES.map((q) => (
        <option key={q.value} value={q.value} label={q.label} />
      ))}
    </datalist>
  )
}
