import { app, BrowserWindow } from 'electron'
import { autoUpdater } from 'electron-updater'
import { logger } from './logger'
import { getSettings } from './settings-store'

type WindowGetter = () => BrowserWindow | null

const CHECK_INTERVAL_MS = 2 * 60 * 60 * 1000

let listenersReady = false
let checkTimer: ReturnType<typeof setInterval> | null = null

// Les builds macOS ne sont pas signés avec un Developer ID (pas de licence Apple).
// electron-updater valide la signature du bundle avant d'appliquer une mise à
// jour : sur darwin il échouerait systématiquement, en boucle toutes les 2 h.
// Les utilisateurs mac mettent donc à jour manuellement via les releases GitHub.
export const updatesSupported = process.platform !== 'darwin'

export function initAutoUpdater(getWindow: WindowGetter): void {
  if (!updatesSupported) {
    logger.info('[updater] Disabled on macOS (unsigned build) — manual updates only')
    return
  }

  autoUpdater.logger = logger as any
  autoUpdater.autoDownload = false
  autoUpdater.autoInstallOnAppQuit = false
  autoUpdater.disableWebInstaller = true

  // Hardened: nothing is downloaded or installed without the user. Every new
  // version (patch included) is only announced; the user fetches it from the
  // GitHub releases page themselves.
  autoUpdater.on('update-available', (info) => {
    logger.info(`[updater] Update ${info.version} available — notifying renderer (no auto-download)`)
    getWindow()?.webContents.send('updater:major-minor-available', { version: info.version })
  })

  autoUpdater.on('update-downloaded', (info) => {
    logger.info(`[updater] Patch ${info.version} downloaded — applying now`)
    getWindow()?.webContents.send('updater:applying', { version: info.version })
    // Small delay so the renderer can render the "Applying…" panel before quit
    setTimeout(() => {
      autoUpdater.quitAndInstall(true, true)
    }, 800)
  })

  autoUpdater.on('update-not-available', () => {
    logger.info('[updater] App is up to date')
  })

  autoUpdater.on('error', (err: Error) => {
    logger.error(`[updater] Error: ${err.message}`)
  })

  listenersReady = true

  // Settings → Application → Network. Hardened: off unless the user turned it on,
  // so a fresh install makes no network request on its own.
  if (getSettings(app.getPath('userData')).autoUpdateCheck !== true) {
    logger.info('[updater] Automatic update checks are off (enable in Settings → Application → Network)')
    return
  }

  // Check immediately on startup so it can apply during the setup screen
  autoUpdater.checkForUpdates().catch((err: Error) => {
    logger.error(`[updater] Initial check failed: ${err.message}`)
  })
  startPeriodicChecks()
}

/**
 * Applies a change of the "Check for updates automatically" setting while the
 * app runs. Turning it back on only restarts the periodic check: the next one
 * happens 2 hours later, or at the next launch.
 */
export function setAutoUpdateCheck(enabled: boolean): void {
  if (!updatesSupported || !listenersReady) return
  if (enabled) {
    startPeriodicChecks()
    logger.info('[updater] Automatic update checks turned on')
  } else {
    if (checkTimer) clearInterval(checkTimer)
    checkTimer = null
    logger.info('[updater] Automatic update checks turned off')
  }
}

// Re-check every 2 hours for long-running sessions
function startPeriodicChecks(): void {
  if (checkTimer) return
  checkTimer = setInterval(() => {
    autoUpdater.checkForUpdates().catch(() => {})
  }, CHECK_INTERVAL_MS)
}
