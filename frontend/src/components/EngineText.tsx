import { MASK } from '@/lib/format'
import { usePrefs } from '@/lib/prefs'

const AMOUNT = /\b([A-Z]{3}) -?\d[\d,]*(?:\.\d+)?/g

/** A sentence the engine wrote. It can contain amounts, so it honours "hide amounts" too. */
export function EngineText({ children }: { children: string }) {
  const { maskAmounts } = usePrefs()
  return <>{maskAmounts ? children.replace(AMOUNT, `$1 ${MASK}`) : children}</>
}
