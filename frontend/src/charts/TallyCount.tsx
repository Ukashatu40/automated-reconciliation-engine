import './charts.css'

const PER_GATE = 5
const MAX_MARKS = 25
const TICK_GAP = 7
const GATE_W = 40
const H = 30

/** A small number counted in tally marks: four strokes and a strike. Decorative: the caller
 *  always prints the number beside it. Past 25 the marks stop, the number does not. */
export function TallyCount({ count, tone }: { count: number; tone?: 'danger' | 'warn' }) {
  const marks = Math.min(count, MAX_MARKS)
  const gates = Math.max(1, Math.ceil(marks / PER_GATE))
  return (
    <svg
      className="tallycount"
      viewBox={`0 0 ${gates * GATE_W} ${H}`}
      width={gates * GATE_W}
      height={H}
      data-tone={tone}
      aria-hidden="true"
    >
      {count === 0 && <line x1={2} x2={GATE_W - 14} y1={H - 3} y2={H - 3} data-empty />}
      {Array.from({ length: marks }, (_, i) => {
        const x = Math.floor(i / PER_GATE) * GATE_W + 4
        const slot = i % PER_GATE
        return slot < PER_GATE - 1 ? (
          <line key={i} x1={x + slot * TICK_GAP} x2={x + slot * TICK_GAP} y1={3} y2={H - 3} />
        ) : (
          <line key={i} x1={x - 3} x2={x + 3 * TICK_GAP + 4} y1={H - 7} y2={7} />
        )
      })}
    </svg>
  )
}
