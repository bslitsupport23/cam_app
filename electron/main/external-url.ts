import { shell } from 'electron'
import { logger } from './logger'
import { isSandboxed } from './sandbox'

/**
 * Only web links may leave the app. shell.openExternal hands the URL to the OS,
 * which also runs file://, smb://, ms-msdt: and other protocol handlers — a way
 * to launch programs if a page in the window ever got hostile input.
 */
export function isSafeExternalUrl(url: unknown): url is string {
  if (typeof url !== 'string') return false
  try {
    const { protocol } = new URL(url)
    return protocol === 'https:' || protocol === 'http:'
  } catch {
    return false
  }
}

export async function openExternalSafe(url: unknown): Promise<void> {
  if (!isSafeExternalUrl(url)) {
    logger.warn(`[shell] Refused to open external URL: ${String(url).slice(0, 200)}`)
    throw new Error('Only http(s) links can be opened')
  }
  if (isSandboxed()) {
    // Opening a browser would leave the offline sandbox.
    logger.warn(`[shell] Offline sandbox: not opening ${url.slice(0, 200)}`)
    throw new Error('Modly runs offline: links are not opened')
  }
  await shell.openExternal(url)
}
