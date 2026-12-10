import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/lib/ops.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const ops = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

const day = (overrides = {}) => ({
  day: '2026-12-10', turns: 0, p50_seconds: null, p90_seconds: null, server_errors: 0, failed_turns: 0,
  no_credit: 0, rate_limited: 0, model_calls: 0, model_failures: 0, input_tokens: 0, output_tokens: 0,
  cost_usd: null, ...overrides,
});

test('a figure that does not exist is a dash, never a zero', () => {
  assert.equal(ops.seconds(null), '–');
  assert.equal(ops.cost(null), '–');
  assert.equal(ops.seconds(4.25), '4.3 s');
});

test('a cost under a cent is not rounded away', () => {
  assert.equal(ops.cost(0.0042), '$0.0042');
  assert.equal(ops.cost(1.5), '$1.50');
  assert.equal(ops.cost(0), '$0.00');
});

test('errors are failed requests plus chat turns that broke part-way', () => {
  assert.equal(ops.errors(day({ server_errors: 2, failed_turns: 3 })), 5);
});

test('a day is labelled as the UTC day it is, wherever the browser is', () => {
  assert.equal(ops.dayLabel('2026-12-10'), 'Thu 10 Dec');
  assert.equal(ops.count(1234567), '1,234,567');
});

test('the last full day is yesterday, or the only day when there is one', () => {
  const days = [day({ day: '2026-12-09' }), day({ day: '2026-12-10' })];
  assert.equal(ops.lastFullDay(days).day, '2026-12-09');
  assert.equal(ops.lastFullDay(days.slice(1)).day, '2026-12-10');
  assert.equal(ops.lastFullDay([]), null);
});

test('a stored time is worded in UTC, and a missing one is a dash', () => {
  assert.equal(ops.when('2026-12-10T04:07:54.123456+00:00'), '10 Dec 2026, 04:07 UTC');
  assert.equal(ops.when(null), '–');
});

test('an admin action reads as words, with a switch by its title and an account by its id', () => {
  const entry = (action, target = '', detail = '') => ({ at: '', admin_email: 'a@example.com', action, target, detail });
  assert.equal(ops.logLine(entry('switch.off', 'signups')), 'Turned off new accounts');
  assert.equal(ops.logLine(entry('switch.on', 'reminders')), 'Turned back on reminder emails');
  assert.equal(ops.logLine(entry('account.disable', '1a2b3c')), 'Disabled an account 1a2b3c');
  assert.equal(ops.logLine(entry('stats.view', '', '7 days')), 'Read the figures (7 days)');
  assert.equal(ops.logLine(entry('something.new', 'x')), 'something.new x');
});

test('inviting and beta changes read as words in the record', () => {
  const entry = (action, target = '', detail = '') => ({ at: '', admin_email: 'a@example.com', action, target, detail });
  assert.equal(ops.logLine(entry('invite.create', '1a2b3c', 'emailed')), 'Sent an invitation 1a2b3c (emailed)');
  assert.equal(ops.logLine(entry('account.beta', '9f8e')), 'Made an account a beta tester 9f8e');
});
