// Portable + offline sandbox. Imported FIRST by index.ts: module code here runs
// before any other module asks Electron for a path.
//
// Packaged Windows build:
//  - Portable: every file the app (and every Python it starts) writes goes to
//    <folder of Modly.exe>/ModlyData. Nothing in %APPDATA%, %TEMP% or the
//    user's profile.
//  - Offline: no request may leave the machine. Chromium gets a dead proxy and
//    a request filter, Node sockets are refused unless loopback, Python gets
//    the same guard (services/offline_guard.py) plus the HF/pip offline vars.
//
// Dev (`npm run dev`) keeps the normal paths and network, so the dev server
// and tooling work. MODLY_SANDBOX=1 turns the sandbox on in dev for testing.

import { app, session } from 'electron'
import { mkdirSync } from 'fs'
import { Socket } from 'net'
import { dirname } from 'path'
import { isLocalUrl, isLoopbackHost, portableDirs, sandboxEnv, type PortableDirs } from './sandbox-policy'

const enabled = (app.isPackaged && process.platform === 'win32') || process.env['MODLY_SANDBOX'] === '1'

let dirs: PortableDirs | null = null

function exeDir(): string {
  // electron-builder's single-file "portable" target runs from a temp copy and
  // says where the real exe is; the zip build runs in place.
  return process.env['PORTABLE_EXECUTABLE_DIR'] || dirname(process.execPath)
}

if (enabled) {
  dirs = portableDirs(exeDir())
  for (const dir of [dirs.root, dirs.userData, dirs.temp, dirs.cache, dirs.home, dirs.crashDumps, dirs.logs, dirs.documents]) {
    mkdirSync(dir, { recursive: true })
  }
  app.setPath('userData', dirs.userData)
  app.setPath('sessionData', dirs.userData)
  app.setPath('temp', dirs.temp)
  app.setPath('crashDumps', dirs.crashDumps)
  app.setPath('documents', dirs.documents)
  app.setAppLogsPath(dirs.logs)

  // Children (Python API, extensions, processors) inherit this.
  Object.assign(process.env, sandboxEnv(dirs, true))

  // Chromium: send anything that is not loopback to a closed port.
  app.commandLine.appendSwitch('proxy-server', '127.0.0.1:9')
  app.commandLine.appendSwitch('proxy-bypass-list', '127.0.0.1;localhost;[::1]')
  // No background Chromium services (variations, component updates, domain reliability).
  app.commandLine.appendSwitch('disable-background-networking')
  app.commandLine.appendSwitch('disable-component-update')
  app.commandLine.appendSwitch('disable-domain-reliability')
  app.commandLine.appendSwitch('no-pings')
  app.commandLine.appendSwitch('dns-prefetch-disable')

  lockNodeSockets()
}

/** Refuse every Node TCP connection that is not to this machine. */
function lockNodeSockets(): void {
  const original = Socket.prototype.connect
  Socket.prototype.connect = function patchedConnect(this: Socket, ...args: unknown[]) {
    // net.connect()/http hand over their already-normalized [options, cb] array.
    const first = Array.isArray(args[0]) ? (args[0] as unknown[])[0] : args[0]
    let host: string | undefined
    let isPipe = false
    if (typeof first === 'object' && first !== null) {
      const options = first as { host?: string; path?: string }
      host = options.host
      isPipe = typeof options.path === 'string'
    } else if (typeof first === 'string' && Number.isNaN(Number(first))) {
      isPipe = true // named pipe / unix socket path
    } else if (!Array.isArray(args[0]) && typeof args[1] === 'string') {
      host = args[1]
    }
    if (!isPipe && host !== undefined && !isLoopbackHost(host)) {
      const error = new Error(`Modly runs offline: connection to ${host} blocked`) as NodeJS.ErrnoException
      error.code = 'EOFFLINE'
      process.nextTick(() => this.destroy(error))
      return this
    }
    return (original as (...a: unknown[]) => Socket).apply(this, args)
  } as typeof Socket.prototype.connect
}

/** True when the sandbox is on (packaged Windows, or MODLY_SANDBOX=1). */
export function isSandboxed(): boolean {
  return enabled
}

export function getPortableDirs(): PortableDirs | null {
  return dirs
}

/**
 * Block non-local requests from every page and from Electron's net module.
 * Call once the app is ready. A session takes a single onBeforeRequest
 * listener: this is the only one.
 */
export function installRequestFilter(extraSchemes: readonly string[]): void {
  if (!enabled) return
  session.defaultSession.webRequest.onBeforeRequest((details, callback) => {
    const allowed = isLocalUrl(details.url, extraSchemes)
    if (!allowed) console.warn(`[sandbox] blocked ${details.url}`)
    callback({ cancel: !allowed })
  })
}
