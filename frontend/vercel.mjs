// Vercel's configuration, doing what nginx.conf does under Docker: the browser only ever talks to
// one origin, and /api and /health are forwarded to the engine. Set RECON_API_URL in the Vercel
// project to the engine's address, such as https://reconciliation-engine.onrender.com.

function engineAddress() {
  const address = process.env.RECON_API_URL
  if (!address) {
    throw new Error('Set RECON_API_URL in the Vercel project: the https address of the engine.')
  }
  const url = new URL(address)
  if (url.protocol !== 'https:') throw new Error('RECON_API_URL must start with https://')
  return url.origin
}

const engine = engineAddress()

// A test keeps these equal to security-headers.conf.
const securityHeaders = {
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'no-referrer',
  'Permissions-Policy':
    'camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-origin',
}

export const config = {
  framework: 'vite',
  rewrites: [
    { source: '/api/:path*', destination: `${engine}/api/:path*` },
    { source: '/health/:path*', destination: `${engine}/health/:path*` },
    // Every other address is the dashboard's own; a missing asset stays a 404.
    { source: '/((?!assets/).*)', destination: '/index.html' },
  ],
  headers: [
    {
      source: '/(.*)',
      headers: Object.entries(securityHeaders).map(([key, value]) => ({ key, value })),
    },
    {
      source: '/assets/(.*)',
      headers: [{ key: 'Cache-Control', value: 'public, max-age=31536000, immutable' }],
    },
  ],
}
