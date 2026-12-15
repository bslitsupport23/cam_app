/**
 * Install api/requirements.txt straight into resources/python-embed, so the
 * packaged app needs no venv, no pip and no network at first run.
 *
 *   1. pip install -r api/requirements.txt into the bundled Python (CI only:
 *      this is the one step that downloads, on the build machine).
 *   2. Copy api/services/offline_guard.py to Lib/sitecustomize.py: every Python
 *      started from the bundle refuses non-loopback connections when the app
 *      sets MODLY_OFFLINE=1.
 *   3. Write modly-prebundled.json with the requirements hash. The app checks
 *      it (electron/main/python-setup.ts isPrebundled) with the same hash.
 */
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { copyFileSync, existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const embed = join(root, 'resources', 'python-embed')
const python = process.platform === 'win32' ? join(embed, 'python.exe') : join(embed, 'bin', 'python3')
const requirements = join(root, 'api', 'requirements.txt')

if (!existsSync(python)) {
  console.error(`[prebundle] Bundled Python not found at ${python}; run scripts/download-python-embed.js first.`)
  process.exit(1)
}

const env = { ...process.env }
for (const name of ['PYTHONHOME', 'PYTHONPATH', 'PIP_USER', 'PIP_TARGET', 'PIP_PREFIX', 'VIRTUAL_ENV']) delete env[name]

const run = (args) => execFileSync(python, args, { stdio: 'inherit', env })

run(['-m', 'pip', 'install', '--upgrade', 'pip', '--no-warn-script-location'])
run(['-m', 'pip', 'install', '-r', requirements, '--no-warn-script-location', '--no-cache-dir'])
try { run(['-m', 'pip', 'check']) } catch { console.warn('[prebundle] pip check reported problems (see above)') }

const libDir = process.platform === 'win32'
  ? join(embed, 'Lib')
  : execFileSync(python, ['-c', 'import sysconfig; print(sysconfig.get_paths()["stdlib"])'], { env }).toString().trim()
copyFileSync(join(root, 'api', 'services', 'offline_guard.py'), join(libDir, 'sitecustomize.py'))

// Same hash as python-setup.ts hashRequirements(): sha256 of the utf-8 text.
const requirementsHash = createHash('sha256').update(readFileSync(requirements, 'utf-8')).digest('hex')
writeFileSync(join(embed, 'modly-prebundled.json'), JSON.stringify({ requirementsHash }, null, 2))

// Smoke test: the API's own imports work with the guard on.
execFileSync(python, ['-c', [
  'import sys, socket',
  `sys.path.insert(0, ${JSON.stringify(join(root, 'api'))})`,
  'import cv2, shapely, trimesh, mapbox_earcut, fastapi, uvicorn, pymeshlab',
  'import services, services.drawing3d',
  'from services import offline_guard',
  'assert offline_guard.is_installed(), "offline guard is not on"',
  'try:',
  '    socket.getaddrinfo("pypi.org", 443)',
  'except OSError:',
  '    print("[prebundle] offline guard OK")',
  'else:',
  '    raise SystemExit("offline guard let a DNS lookup through")',
].join('\n')], { stdio: 'inherit', env: { ...env, MODLY_OFFLINE: '1' } })

console.log(`[prebundle] Done. requirements ${requirementsHash.slice(0, 12)}…`)
