import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

// A person is never shown a status number or the server's raw text: every failed request
// becomes a RequestFailed whose message is a sentence.

const source = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source.replaceAll('import.meta.env', '({})'), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const api = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

// The real waits for a restarting backend add up to about 25 seconds.
api.restartRetry.delaysMs = [1, 1, 1];

const csrf = () => new Response(JSON.stringify({ csrf_token: 'token' }), { headers: { 'Content-Type': 'application/json' } });

/** Answer every request but the CSRF one with `reply()`, and keep the console quiet. */
function serve(t, reply) {
  t.mock.method(console, 'warn', () => {});
  t.mock.method(console, 'error', () => {});
  t.mock.method(globalThis, 'fetch', async (url) => (url === '/auth/csrf' ? csrf() : reply()));
}

async function caught(promise) {
  try { await promise; } catch (err) { return err; }
  assert.fail('the request should have failed');
}

/** What a proxy or a crashed server sends back: no sentence written for a person. */
const RAW = [
  [502, ''],
  [502, '<html><body><h1>502 Bad Gateway</h1></body></html>'],
  [503, 'upstream connect error'],
  [504, ''],
  [500, 'Internal Server Error'],
  [404, 'Not Found'],
  [422, JSON.stringify({ detail: [{ loc: ['body', 'message'], msg: 'Field required', type: 'missing' }] })],
];

const CALLS = {
  'a chat message': () => api.streamChat('buy milk', 'pm-1', () => {}),
  'the schedule': () => api.fetchPmSchedule('pm-1'),
  'saving the schedule': () => api.savePmSchedule('pm-1', { version: 1, entries: [] }),
  'a calendar sync': () => api.syncGoogleCalendar('pm-1'),
  'the tasks': () => api.fetchPmTasks(),
  'what Kairo remembers': () => api.fetchPmMemory(),
  'signing in': () => api.authLogin('person@example.com', 'password'),
  'creating an account': () => api.authSignup('person@example.com', 'password', 'Person'),
  'the demo': () => api.authDemo(),
  'the account': () => api.authMe(),
  'an account setting': () => api.fetchSecurity(),
  'a report': () => api.reportTurn('pm-1', 'message', 'reply', ''),
};

for (const [name, call] of Object.entries(CALLS)) {
  test(`${name}: a failure with no sentence from the server shows no code and none of its text`, async (t) => {
    for (const [status, body] of RAW) {
      serve(t, () => new Response(body, { status }));
      const err = await caught(call());
      assert.ok(err instanceof api.RequestFailed, `${status}: ${err}`);
      assert.equal(err.status, status);
      assert.doesNotMatch(err.message, /\d/, `${status} gave "${err.message}"`);
      assert.doesNotMatch(err.message, /gateway|internal server|not found|upstream|html|field required|\[object/i);
      assert.match(err.message, /^[A-Z].*\.$/, `"${err.message}" is not a sentence`);
      t.mock.restoreAll();
    }
  });
}

const reply = (...lines) => new Response(lines.map((line) => `data: ${line}\n\n`).join(''), {
  status: 200, headers: { 'Content-Type': 'text/event-stream' },
});

test('a message sent while the backend restarts is sent again until it is answered', async (t) => {
  // The proxy cannot resend a request that has a body, so the web app does.
  const keys = [];
  const answers = [() => new Response('', { status: 502 }), () => new Response('', { status: 502 }),
    () => reply('{"token":"Added task."}', '[DONE]')];
  t.mock.method(console, 'warn', () => {});
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === '/auth/csrf') return csrf();
    keys.push(new Headers(options.headers).get('Idempotency-Key'));
    return answers.shift()();
  });
  const progress = [];
  const turn = await api.streamChat('buy milk', 'pm-1', () => {}, undefined, (status) => progress.push(status));
  assert.equal(turn.reply, 'Added task.');
  assert.equal(keys.length, 3);
  assert.equal(new Set(keys).size, 1);          // one message, however many times it was sent
  assert.deepEqual(progress, ['reconnecting…', 'reconnecting…']);
});

test('a backend that stays away is described as out of reach once the waits run out', async (t) => {
  let calls = 0;
  serve(t, () => { calls += 1; return new Response('', { status: 502 }); });
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.message, api.UNREACHABLE);
  assert.equal(calls, 1 + api.restartRetry.delaysMs.length);
});

test('no further try starts once the time allowed for a restart has passed', async (t) => {
  // The proxy holds a try for up to 30 seconds when the backend is down for good.
  api.restartRetry.giveUpAfterMs = 30;
  t.after(() => { api.restartRetry.giveUpAfterMs = 25_000; });
  let calls = 0;
  t.mock.method(console, 'warn', () => {});
  t.mock.method(globalThis, 'fetch', async (url) => {
    if (url === '/auth/csrf') return csrf();
    calls += 1;
    await new Promise((held) => setTimeout(held, 50));
    return new Response('', { status: 502 });
  });
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.message, api.UNREACHABLE);
  assert.equal(calls, 1);
});

test('Kairo\'s own refusal is not mistaken for a restart', async (t) => {
  let calls = 0;
  serve(t, () => { calls += 1; return new Response(JSON.stringify({ detail: 'Chat is paused while we fix a problem.' }), { status: 503 }); });
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.fromServer, true);
  assert.equal(calls, 2);          // the one ordinary retry, not the long wait
});

test('Stop ends the wait for a restarting backend at once', async (t) => {
  api.restartRetry.delaysMs = [60_000];
  t.after(() => { api.restartRetry.delaysMs = [1, 1, 1]; });
  serve(t, () => new Response('', { status: 502 }));
  const stop = new AbortController();
  const sent = caught(api.streamChat('buy milk', 'pm-1', () => {}, stop.signal));
  setTimeout(() => stop.abort(), 20);
  const started = Date.now();
  assert.equal((await sent).name, 'AbortError');
  assert.ok(Date.now() - started < 2000);
});

test('a sentence the server wrote for the person is shown as it is', async (t) => {
  serve(t, () => new Response(JSON.stringify({ detail: 'Chat is paused while we fix a problem.' }), { status: 503 }));
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.message, 'Chat is paused while we fix a problem.');
  assert.equal(err.status, 503);
});

test('no response at all is the same kind of failure, with no browser wording', async (t) => {
  t.mock.method(console, 'warn', () => {});
  t.mock.method(globalThis, 'fetch', async (url) => {
    if (url === '/auth/csrf') return csrf();
    throw new TypeError('Failed to fetch');
  });
  for (const call of [() => api.fetchPmTasks(), () => api.streamChat('buy milk', 'pm-1', () => {})]) {
    const err = await caught(call());
    assert.ok(err instanceof api.RequestFailed);
    assert.equal(err.status, 0);
    assert.equal(err.message, api.UNREACHABLE);
  }
});

test('stopping a message is still an abort, not a failure', async (t) => {
  t.mock.method(globalThis, 'fetch', async (url) => {
    if (url === '/auth/csrf') return csrf();
    throw new DOMException('Aborted', 'AbortError');
  });
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.name, 'AbortError');
});

test('a reply that stops part way says so in words', async (t) => {
  serve(t, () => new Response('data: {"token":"Added "}\n\n', { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
  const err = await caught(api.streamChat('buy milk', 'pm-1', () => {}));
  assert.equal(err.message, api.REPLY_CUT_OFF);
});

test('whatToSay shows a failed request\'s sentence and nothing of any other error', (t) => {
  t.mock.method(console, 'error', () => {});
  assert.equal(api.whatToSay(new api.RequestFailed('Sign in again.', 401), 'Try again.'), 'Sign in again.');
  assert.equal(api.whatToSay(new TypeError("Cannot read properties of undefined (reading 'id')"), 'Try again.'), 'Try again.');
  assert.equal(api.whatToSay('boom', 'Try again.'), 'Try again.');
});

test('no page builds what it shows from an error by hand', async () => {
  // The API module makes only RequestFailed errors, and pages turn a caught error into words
  // only through whatToSay. A new `err.message` on a page is how a code gets on screen again.
  assert.doesNotMatch(source, /new Error\(/, 'api.ts must throw RequestFailed');
  assert.doesNotMatch(source, /statusText/);
  const root = new URL('../src/', import.meta.url);
  const files = (await readdir(root, { recursive: true })).filter((f) => /\.tsx?$/.test(f) && f !== 'api.ts');
  for (const file of files) {
    const text = await readFile(new URL(file, root), 'utf8');
    assert.doesNotMatch(text, /instanceof Error \?/, `${file} reads an error's message directly`);
    assert.doesNotMatch(text, /\b(e|err|error)\.message\b/, `${file} reads an error's message directly`);
    assert.doesNotMatch(text, /String\((e|err|error)\)/, `${file} shows an error as text`);
  }
});
