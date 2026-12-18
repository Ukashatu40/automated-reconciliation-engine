import { describe, expect, it } from 'vitest'
import nginxHeaders from '../security-headers.conf?raw'
import config from '../vercel.json'

describe('the Vercel configuration', () => {
  it('sends the security headers nginx sends', () => {
    const sent = config.headers.find((rule) => rule.source === '/(.*)')?.headers
    const expected = [...nginxHeaders.matchAll(/^add_header (\S+) "(.*)" always;$/gm)].map(
      ([, key, value]) => ({ key, value }),
    )
    expect(expected.length).toBeGreaterThan(5)
    expect(sent).toEqual(expected)
  })

  it('forwards the API and the health checks to one engine, over https', () => {
    const [api, health] = config.rewrites.map((rule) => rule.destination)
    const engine = new URL(api ?? '').origin
    expect(engine).toMatch(/^https:/)
    expect(api).toBe(`${engine}/api/:path*`)
    expect(health).toBe(`${engine}/health/:path*`)
  })
})
