import type { Auth0Client } from '@auth0/auth0-spa-js'

const DOMAIN    = import.meta.env.VITE_AUTH0_DOMAIN as string | undefined
const CLIENT_ID = import.meta.env.VITE_AUTH0_CLIENT_ID as string | undefined
const AUDIENCE  = import.meta.env.VITE_AUTH0_AUDIENCE as string | undefined

// A demo-mode backend needs no login, so these settings are optional.
export const isLoginConfigured = Boolean(DOMAIN && CLIENT_ID && AUDIENCE)

let clientPromise: Promise<Auth0Client> | null = null

function getClient(): Promise<Auth0Client> {
  clientPromise ??= import('@auth0/auth0-spa-js').then(({ Auth0Client }) => new Auth0Client({
    domain: DOMAIN!,
    clientId: CLIENT_ID!,
    authorizationParams: { audience: AUDIENCE, redirect_uri: window.location.origin },
  }))
  return clientPromise
}

/** The Auth0 access token, or null when nobody is logged in. */
export async function getAccessToken(): Promise<string | null> {
  if (!isLoginConfigured) return null
  try {
    return (await (await getClient()).getTokenSilently()) ?? null
  } catch {
    return null
  }
}

export async function login(): Promise<void> {
  await (await getClient()).loginWithRedirect()
}

/** Finishes a login when Auth0 has just sent the browser back. True if one succeeded. */
export async function completeLogin(): Promise<boolean> {
  const params = new URLSearchParams(window.location.search)
  if (!isLoginConfigured || !params.has('state') || !(params.has('code') || params.has('error'))) return false
  try {
    await (await getClient()).handleRedirectCallback()
    return true
  } catch (err) {
    console.error('Login failed', err)
    return false
  } finally {
    window.history.replaceState({}, '', window.location.pathname)
  }
}

/** fetch() with the login attached when there is one. */
export async function authFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const token = await getAccessToken()
  if (!token) return fetch(url, init)
  return fetch(url, { ...init, headers: { ...init.headers, Authorization: `Bearer ${token}` } })
}
