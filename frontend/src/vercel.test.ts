import { describe, expect, it, vi } from 'vitest'
import nginxHeaders from '../security-headers.conf?raw'

interface Rule {
  source: string
  headers: { key: string; value: string }[]
}
interface VercelConfig {
  rewrites: { source: string; destination: string }[]
  headers: Rule[]
}

async function load(address: string): Promise<VercelConfig> {
  vi.resetModules()
  vi.stubEnv('RECON_API_URL', address)
  const path = '../vercel.mjs'
  const module = (await import(/* @vite-ignore */ path)) as { config: VercelConfig }
  return module.config
}

describe('the Vercel configuration', () => {
  it('sends the security headers nginx sends', async () => {
    const { headers } = await load('https://engine.example')
    const sent = headers.find((rule) => rule.source === '/(.*)')?.headers
    const expected = [...nginxHeaders.matchAll(/^add_header (\S+) "(.*)" always;$/gm)].map(
      ([, key, value]) => ({ key, value }),
    )
    expect(expected.length).toBeGreaterThan(5)
    expect(sent).toEqual(expected)
  })

  it('forwards the API to the engine, whatever the address ends with', async () => {
    const { rewrites } = await load('https://engine.example/')
    expect(rewrites[0]).toEqual({
      source: '/api/:path*',
      destination: 'https://engine.example/api/:path*',
    })
  })

  it('refuses to build without a secure engine address', async () => {
    await expect(load('')).rejects.toThrow('Set RECON_API_URL')
    await expect(load('http://engine.example')).rejects.toThrow('https://')
  })
})
