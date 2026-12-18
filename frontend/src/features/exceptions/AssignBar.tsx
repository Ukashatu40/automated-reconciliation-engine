import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/api/endpoints'
import { useInvalidate } from '@/api/queries'
import { useSession } from '@/auth/session'
import { Button } from '@/components/Button'
import { TextField } from '@/components/Fields'
import { useToast } from '@/components/Toast'
import { formatAssignee, plural } from '@/lib/format'
import { AssigneeOptions } from './AssigneeOptions'

/** Shown while rows are selected. Rows the engine refuses stay selected, with the reason. */
export function AssignBar({
  selected,
  onSelected,
}: {
  selected: ReadonlySet<string>
  onSelected: (ids: ReadonlySet<string>) => void
}) {
  const { me } = useSession()
  const toast = useToast()
  const invalidate = useInvalidate()
  const [assignee, setAssignee] = useState('')

  const assign = useMutation({
    mutationFn: (to: string) =>
      api.assignExceptions({ exception_ids: [...selected], assignee: to }),
    onSuccess: async ({ assigned, refused }, to) => {
      if (assigned.length > 0)
        toast(`${plural(assigned.length, 'exception')} assigned to ${formatAssignee(to)}`)
      if (refused.length > 0)
        toast(`${refused.length} not assigned: ${refused[0]!.reason}`, 'danger')
      onSelected(new Set(refused.map((r) => r.exception_id)))
      setAssignee('')
      await invalidate('exceptions', 'exception')
    },
    onError: (error) =>
      toast(error instanceof Error ? error.message : 'The assignment failed.', 'danger'),
  })

  return (
    <form
      className="assignbar"
      aria-label="Assign the selected exceptions"
      onSubmit={(event) => {
        event.preventDefault()
        assign.mutate(assignee.trim())
      }}
    >
      <strong role="status">{plural(selected.size, 'exception')} selected</strong>
      <TextField
        label="Assign to"
        name="assignee"
        autoComplete="off"
        list="bulk-assignees"
        value={assignee}
        onChange={(event) => setAssignee(event.target.value)}
        required
        maxLength={100}
      />
      <AssigneeOptions id="bulk-assignees" />
      <Button type="submit" variant="primary" busy={assign.isPending}>
        Assign
      </Button>
      {me && (
        <Button disabled={assign.isPending} onClick={() => assign.mutate(me.name)}>
          Assign to me
        </Button>
      )}
      <Button variant="quiet" onClick={() => onSelected(new Set())}>
        Clear selection
      </Button>
    </form>
  )
}
