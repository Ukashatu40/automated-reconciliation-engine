import { useEffect, useId, useRef, useState } from 'react'

const PAUSE_MS = 300

/** Searches once the typing pauses, or at once on Enter. The address bar holds the truth. */
export function SearchField({
  label,
  value,
  onSearch,
  placeholder,
}: {
  label: string
  value: string
  onSearch: (value: string) => void
  placeholder?: string
}) {
  const id = useId()
  const [draft, setDraft] = useState(value)
  const [seen, setSeen] = useState(value)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  if (value !== seen) {
    setSeen(value)
    if (value !== draft.trim()) setDraft(value)
  }
  useEffect(() => () => clearTimeout(timer.current), [])

  const search = (text: string) => {
    clearTimeout(timer.current)
    if (text.trim() !== value) onSearch(text.trim())
  }
  return (
    <form
      role="search"
      className="search"
      onSubmit={(event) => {
        event.preventDefault()
        search(draft)
      }}
    >
      <label className="field" htmlFor={id}>
        <span>{label}</span>
        <input
          id={id}
          type="search"
          name="q"
          className="input"
          autoComplete="off"
          spellCheck={false}
          maxLength={64}
          placeholder={placeholder}
          value={draft}
          onChange={(event) => {
            const text = event.target.value
            setDraft(text)
            clearTimeout(timer.current)
            timer.current = setTimeout(() => search(text), PAUSE_MS)
          }}
        />
      </label>
    </form>
  )
}
