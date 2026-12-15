'use strict'
// electron-updater only compares plain JSON objects (update info) with this,
// where util.isDeepStrictEqual and lodash.isEqual agree.
const { isDeepStrictEqual } = require('node:util')
module.exports = function isEqual(a, b) {
  return isDeepStrictEqual(a, b)
}
