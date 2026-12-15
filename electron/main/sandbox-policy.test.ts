import assert from 'node:assert/strict'
import test from 'node:test'
import { join } from 'node:path'
import { isLocalUrl, isLoopbackHost, portableDirs, sandboxEnv } from './sandbox-policy'

test('isLoopbackHost: only this machine', () => {
  for (const host of ['127.0.0.1', '127.8.9.1', 'localhost', 'LOCALHOST', '::1', '[::1]']) {
    assert.equal(isLoopbackHost(host), true, host)
  }
  for (const host of ['', undefined, null, '10.0.0.1', '192.168.1.5', 'localhost.example.com', 'github.com', '127.0.0.1.nip.io']) {
    assert.equal(isLoopbackHost(host as string), false, String(host))
  }
})

test('isLocalUrl: app pages and the local API pass, the internet does not', () => {
  assert.equal(isLocalUrl('file:///C:/Modly/resources/app.asar/out/renderer/index.html'), true)
  assert.equal(isLocalUrl('http://127.0.0.1:8765/health'), true)
  assert.equal(isLocalUrl('ws://localhost:5173/'), true)
  assert.equal(isLocalUrl('data:image/png;base64,AAAA'), true)
  assert.equal(isLocalUrl('blob:file:///abc'), true)
  assert.equal(isLocalUrl('modly-thumb://thumbnails/a.webp', ['modly-thumb:']), true)
  assert.equal(isLocalUrl('modly-thumb://thumbnails/a.webp'), false)
  assert.equal(isLocalUrl('https://huggingface.co/model'), false)
  assert.equal(isLocalUrl('http://192.168.0.10:8080/'), false)
  assert.equal(isLocalUrl('https://fonts.googleapis.com/css'), false)
  assert.equal(isLocalUrl('ftp://127.0.0.1/'), false)
  assert.equal(isLocalUrl('not a url'), false)
})

test('portableDirs: everything under <exe dir>/ModlyData', () => {
  const dirs = portableDirs(join('D:', 'Tools', 'Modly'))
  const root = join('D:', 'Tools', 'Modly', 'ModlyData')
  assert.equal(dirs.root, root)
  for (const value of Object.values(dirs)) assert.ok(value.startsWith(root), value)
})

test('sandboxEnv: temp, caches and home inside the folder, offline switches on', () => {
  const dirs = portableDirs(join('D:', 'Modly'))
  const env = sandboxEnv(dirs, true)
  for (const key of ['TEMP', 'TMP', 'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'HF_HOME', 'PIP_CACHE_DIR']) {
    assert.ok(env[key]?.startsWith(dirs.root), key)
  }
  assert.equal(env['MODLY_OFFLINE'], '1')
  assert.equal(env['HF_HUB_OFFLINE'], '1')
  assert.equal(env['PIP_NO_INDEX'], '1')
  assert.match(env['HTTPS_PROXY'] ?? '', /^http:\/\/127\.0\.0\.1:/)
  assert.deepEqual(sandboxEnv(null, false), {})
})
