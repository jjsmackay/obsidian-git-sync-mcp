#!/usr/bin/env node
//
// Heartbeat ping for the obsidian-sync sidecar: one GET to SYNC_HEARTBEAT_URL.
//
// Called by `report` after a passing healthcheck. Run it by hand to test the
// wiring: `docker exec <container> heartbeat-ping` prints the outcome and exits
// 0 (sent), 1 (failed) or 2 (no usable URL).
//
// The URL usually carries a secret token, so:
//   * it is read from the environment, never from the command line, which
//     would put it in the process list;
//   * only its host is ever printed, with an error code or HTTP status.
//
// No redirect is followed (node's http.get never does; a 3xx is reported as a
// failure), at most MAX_BYTES of the body are read, and one deadline covers
// DNS, connect and response. Node is the only HTTP client in the image: the
// base ships neither curl nor wget.
//
'use strict';

const DEADLINE_MS = 5000;
const MAX_BYTES = 1024;

const raw = (process.env.SYNC_HEARTBEAT_URL || '').trim();
if (!raw) {
  console.log('heartbeat: SYNC_HEARTBEAT_URL is not set');
  process.exit(2);
}

let url;
try {
  url = new URL(raw);
} catch {
  // Not even the parse error is printed: it quotes the input.
  console.log('heartbeat: SYNC_HEARTBEAT_URL is not a valid URL');
  process.exit(2);
}
if (url.protocol !== 'http:' && url.protocol !== 'https:') {
  console.log('heartbeat: SYNC_HEARTBEAT_URL must be an http(s) URL');
  process.exit(2);
}

const host = url.hostname || '?';

// Exit as soon as the outcome is known, without waiting for sockets to close.
function finish(ok, detail) {
  console.log(`heartbeat: ${ok ? 'sent to' : 'to'} ${host}${ok ? '' : ` failed: ${detail}`}`);
  process.exit(ok ? 0 : 1);
}

setTimeout(() => finish(false, 'timeout'), DEADLINE_MS);

const client = url.protocol === 'https:' ? require('node:https') : require('node:http');

try {
  client
    .get(url, { agent: false }, (res) => {
      const ok = res.statusCode >= 200 && res.statusCode < 300;
      const done = () => finish(ok, `HTTP ${res.statusCode}`);
      let seen = 0;
      res.on('data', (chunk) => {
        seen += chunk.length;
        if (seen >= MAX_BYTES) done();
      });
      res.on('end', done);
      res.on('error', done);
    })
    .on('error', (err) => finish(false, err.code || err.name || 'error'));
} catch (err) {
  finish(false, err.code || err.name || 'error');
}
