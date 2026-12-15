// Pure rules for the offline sandbox, kept free of Electron imports so they
// can be unit-tested directly (see sandbox-policy.test.mjs).

import { join } from 'path'

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]'])

/** Schemes a page or the main process may load without touching the network. */
const LOCAL_SCHEMES = new Set(['file:', 'data:', 'blob:', 'devtools:', 'chrome:', 'about:'])

export function isLoopbackHost(host: string | undefined | null): boolean {
  if (!host) return false
  const h = host.toLowerCase()
  if (LOOPBACK_HOSTS.has(h)) return true
  return /^127(?:\.\d{1,3}){3}$/.test(h)
}

/** True when a request URL stays on this machine. */
export function isLocalUrl(url: string, extraSchemes: readonly string[] = []): boolean {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return false
  }
  if (LOCAL_SCHEMES.has(parsed.protocol) || extraSchemes.includes(parsed.protocol)) return true
  if (parsed.protocol === 'http:' || parsed.protocol === 'https:' || parsed.protocol === 'ws:' || parsed.protocol === 'wss:') {
    return isLoopbackHost(parsed.hostname)
  }
  return false
}

/** Where everything the app writes lives when it runs as a portable folder. */
export interface PortableDirs {
  root: string
  userData: string
  temp: string
  cache: string
  home: string
  crashDumps: string
  logs: string
  documents: string
}

export function portableDirs(exeDir: string): PortableDirs {
  const root = join(exeDir, 'ModlyData')
  return {
    root,
    userData:   join(root, 'app'),
    temp:       join(root, 'temp'),
    cache:      join(root, 'cache'),
    home:       join(root, 'home'),
    crashDumps: join(root, 'crash'),
    logs:       join(root, 'app', 'logs'),
    documents:  join(root, 'data'),
  }
}

/**
 * Environment for every child process: temp, caches and the home folder point
 * inside the portable folder, and the offline switches are on, so Python
 * packages neither write elsewhere nor try the network.
 */
export function sandboxEnv(dirs: PortableDirs | null, offline: boolean): Record<string, string> {
  const env: Record<string, string> = {}
  if (dirs) {
    Object.assign(env, {
      TEMP: dirs.temp,
      TMP: dirs.temp,
      TMPDIR: dirs.temp,
      USERPROFILE: dirs.home,
      HOME: dirs.home,
      APPDATA: join(dirs.home, 'AppData', 'Roaming'),
      LOCALAPPDATA: join(dirs.home, 'AppData', 'Local'),
      XDG_CACHE_HOME: dirs.cache,
      HF_HOME: join(dirs.cache, 'huggingface'),
      TORCH_HOME: join(dirs.cache, 'torch'),
      MPLCONFIGDIR: join(dirs.cache, 'matplotlib'),
      PIP_CACHE_DIR: join(dirs.cache, 'pip'),
      PYTHONPYCACHEPREFIX: join(dirs.cache, 'pycache'),
      NUMBA_CACHE_DIR: join(dirs.cache, 'numba'),
    })
  }
  if (offline) {
    Object.assign(env, {
      MODLY_OFFLINE: '1',
      HF_HUB_OFFLINE: '1',
      TRANSFORMERS_OFFLINE: '1',
      HF_DATASETS_OFFLINE: '1',
      PIP_NO_INDEX: '1',
      NO_PROXY: '127.0.0.1,localhost,::1',
      // A dead loopback port: anything that ignores the guards still cannot reach out.
      HTTP_PROXY: 'http://127.0.0.1:9',
      HTTPS_PROXY: 'http://127.0.0.1:9',
      ALL_PROXY: 'http://127.0.0.1:9',
    })
  }
  return env
}
