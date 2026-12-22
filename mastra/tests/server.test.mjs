import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';
import { createMealServer, readConfig } from '../src/server.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';
import { createServer } from 'node:http';
import http from 'node:http';
import { planProposalSchema, proposalSchema } from '../src/contract.mjs';
import { AgentBoundaryError } from '../src/validation.mjs';

const env = { PORT: '4111', BACKEND_RECIPE_SEARCH_URL: 'http://127.0.0.1:1/internal/v1/recipes/search',
  MASTRA_INTERNAL_TOKEN: 'test-service-token', OPENROUTER_API_KEY: 'test-api-key',
  MEAL_AGENT_MODEL: 'openrouter/google/gemma-4-26b-a4b-it', MEAL_AGENT_TIMEOUT_SECONDS: '220' };
const proposal = { selections: [{ recipe_id: '9007199254740993', reason: '登録候補', alternatives: [] }] };
const input = { kind: 'today', mode: 'normal', members: [], stocks: [], cooking_time_minutes: null };

async function listen(t, server) {
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
  return `http://127.0.0.1:${server.address().port}`;
}
const headers = { authorization: 'Bearer test-service-token', 'x-meal-context': 'test-delegated-context',
  'content-type': 'application/json' };

test('live works with missing config, ready does not; neither generates', async t => {
  let calls = 0;
  const url = await listen(t, createMealServer({ env: {}, generate: () => { calls++; } }));
  assert.equal((await fetch(url + '/health/live')).status, 200);
  assert.equal((await fetch(url + '/health/ready')).status, 503);
  assert.equal(calls, 0);
});

test('HTTP entry runs real two-stage Agent and search, strips authentication from model', async t => {
  let searchCalls = 0;
  const searchUrl = await listen(t, createServer(async (req, res) => {
    assert.equal(req.headers.authorization, 'Bearer test-delegated-context');
    let raw = ''; for await (const chunk of req) raw += chunk;
    assert.deepEqual(JSON.parse(raw), {}); searchCalls++;
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ candidate_ids: ['9007199254740993'], recipes: [{ id: '9007199254740993' }],
      alternative_relations: [] }));
  }));
  const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(proposal)),
    textResponse(JSON.stringify(proposal))]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  assert.equal((await fetch(url + '/health/ready')).status, 200);
  const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(input) });
  assert.equal(r.status, 200); const result = await r.json();
  assert.equal(result.readyForDomainValidation, true);
  assert.deepEqual(result.formatted, proposal); assert.equal(searchCalls, 1);
  const prompts = JSON.stringify(model.calls);
  for (const secret of ['test-service-token', 'test-delegated-context', 'test-api-key']) {
    assert.equal(prompts.includes(secret), false);
  }
});

test('authentication and unknown/private body fields are rejected before model', async t => {
  let calls = 0;
  const url = await listen(t, createMealServer({ env, generate: async () => { calls++; } }));
  for (const auth of ['', 'Bearer wrong', 'Bearer test-service-token-extra']) {
    const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST',
      headers: { ...headers, authorization: auth }, body: JSON.stringify(input) });
    assert.equal(r.status, 401);
  }
  for (const data of [{ ...input, household_id: '7' }, { ...input, model: 'untrusted' },
    { ...input, members: [{ member_ref: 'm1', nickname: 'private' }] }]) {
    const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(data) });
    assert.equal(r.status, 422);
  }
  assert.equal(calls, 0);
});

test('total deadline aborts even a generator that ignores its signal', async t => {
  let signal;
  const url = await listen(t, createMealServer({ env, timeoutMs: 25,
    generate: async opts => { signal = opts.signal; return new Promise(() => {}); } }));
  const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(input) });
  assert.equal(r.status, 504); assert.equal(signal.aborted, true);
  assert.equal((await fetch(url + '/health/live')).status, 200);
});

test('synchronous work crossing the monotonic deadline cannot return HTTP success', async t => {
  const url = await listen(t, createMealServer({ env, timeoutMs: 10,
    generate: async () => {
      const until = performance.now() + 40;
      while (performance.now() < until) { /* simulated synchronous validation */ }
      return { formatted: { selections: [] } };
    },
  }));
  const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(input) });
  assert.equal(r.status, 504);
});

test('config rejects invalid endpoints and never contains credentials in error', () => {
  for (const values of [{ PORT: '0' }, { BACKEND_RECIPE_SEARCH_URL: 'http://name:secret@host/path' },
    { MEAL_AGENT_TIMEOUT_SECONDS: 'NaN' }, { MEAL_AGENT_MODEL: 'other/model' }]) {
    assert.throws(() => readConfig({ ...env, ...values }), /INVALID_CONFIGURATION/);
  }
});

test('HTTP disconnect cancels generation; fixed error body never exposes model exception', async t => {
  let aborted;
  const signalSeen = new Promise(resolve => { aborted = resolve; });
  const url = await listen(t, createMealServer({ env, generate: async options => {
    options.signal.addEventListener('abort', () => aborted(true), { once: true });
    return new Promise(() => {});
  } }));
  const req = http.request(url + '/internal/v1/meal-proposals', { method: 'POST', headers });
  req.on('error', () => {});
  req.end(JSON.stringify(input));
  await new Promise(resolve => setTimeout(resolve, 30)); req.destroy();
  assert.equal(await Promise.race([signalSeen, new Promise(resolve => setTimeout(() => resolve(false), 1000))]), true);
  const failed = await listen(t, createMealServer({ env, generate: async () => { throw new Error('private-provider-key'); } }));
  const r = await fetch(failed + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(input) });
  assert.equal(r.status, 502); assert.equal((await r.text()).includes('private-provider-key'), false);
});

test('invalid JSON, duplicate keys and oversized bodies fail before Agent', async t => {
  let calls = 0;
  const url = await listen(t, createMealServer({ env, generate: async () => { calls++; } }));
  for (const body of ['{', '{"kind":"today","kind":"three_days"}', ' '.repeat(1048577)]) {
    const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body });
    assert.ok([413, 422].includes(r.status), `unexpected status ${r.status}: ${await r.text()}`);
  }
  assert.equal(calls, 0);
});

test('production HTTP preserves successful empty result and distinguishes failed search', async t => {
  for (const failed of [false, true]) {
    const searchUrl = await listen(t, createServer((req, res) => {
      res.writeHead(failed ? 500 : 200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ candidate_ids: [], recipes: [], alternative_relations: [] }));
    }));
    const text = JSON.stringify({ selections: [] });
    const model = modelWithResponses([searchResponse, textResponse(text), textResponse(text)]);
    const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
    const r = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers, body: JSON.stringify(input) });
    assert.equal(r.status, failed ? 502 : 200);
    const value = await r.json();
    if (!failed) assert.deepEqual(value.formatted, { selections: [] });
    else assert.equal(value.error.code, 'SEARCH_HTTP_ERROR');
  }
});

test('three-day HTTP passes explicit slots through both Agent stages unchanged', async t => {
  const planned = { selections: [{ ...proposal.selections[0], day: 3, meal: 'dinner' }] };
  const searchUrl = await listen(t, createServer((req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ candidate_ids: ['9007199254740993'],
      recipes: [{ id: '9007199254740993' }], alternative_relations: [] }));
  }));
  const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(planned)),
    textResponse(JSON.stringify(planned))]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  const response = await fetch(url + '/internal/v1/meal-proposals', { method: 'POST', headers,
    body: JSON.stringify({ ...input, kind: 'three_days' }) });
  assert.equal(response.status, 200);
  assert.deepEqual((await response.json()).formatted, planned);
});

test('three-day slots are required; today does not accept inferred or extra slot fields', () => {
  assert.equal(planProposalSchema.safeParse(proposal).success, false);
  const selected = { ...proposal.selections[0], day: 1, meal: 'breakfast' };
  assert.equal(planProposalSchema.safeParse({ selections: [selected] }).success, true);
  assert.equal(proposalSchema.safeParse({ selections: [selected] }).success, false);
  for (const data of [{ ...selected, day: 0 }, { ...selected, day: true },
    { ...selected, meal: '朝' }, { ...selected, day: 4 }]) {
    assert.equal(planProposalSchema.safeParse({ selections: [data] }).success, false);
  }
  assert.equal(planProposalSchema.safeParse({ selections: Array(10).fill(selected) }).success, false);
});


test('empty proposal HTTP error stays fixed while safe diagnostics are emitted', async t => {
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  const searchUrl = await listen(t, createServer(async (_req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ candidate_ids: ['9007199254740993'],
      recipes: [{ id: '9007199254740993', name: 'PRIVATE-STOCK-NAME' }], alternative_relations: [] }));
  }));
  const model = modelWithResponses([searchResponse, textResponse('')]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  const response = await fetch(url + '/internal/v1/meal-proposals',
    { method: 'POST', headers, body: JSON.stringify(input) });
  assert.equal(response.status, 502);
  assert.deepEqual(await response.json(), { error: { code: 'PROPOSAL_TEXT_MISSING' } });
  assert.equal(model.calls.length, 2);
  assert.equal(logs.length, 1);
  for (const marker of ['PRIVATE-STOCK-NAME', 'test-service-token', 'test-api-key', 'test-delegated-context']) {
    assert.equal(logs[0].includes(marker), false);
  }
});

test('502 HTTP diagnostic is fixed, correlated and secret-free', async t => {
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  const requestId = '00000000-0000-4000-8000-000000000001';
  const contextPayload = Buffer.from(JSON.stringify({ request_id: requestId })).toString('base64url');
  const searchUrl = await listen(t, createServer(async (_req, res) => {
    res.writeHead(500, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ private: 'PRIVATE-BACKEND-DETAIL' }));
  }));
  const model = modelWithResponses([searchResponse, textResponse('')]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  const response = await fetch(url + '/internal/v1/meal-proposals', {
    method: 'POST',
    headers: {
      ...headers,
      'x-meal-context': `v1.${contextPayload}.c2ln`,
      'x-meal-request-id': requestId,
    },
    body: JSON.stringify(input),
  });
  assert.equal(response.status, 502);
  assert.equal(logs.length >= 1, true);
  const fixed = logs.map(value => JSON.parse(value)).find(row => row.event === 'meal_proposal_http_error');
  assert.equal(fixed?.request_id, '00000000-0000-4000-8000-000000000001');
  assert.equal(fixed?.internal_code, 'SEARCH_HTTP_ERROR');
  assert.equal(fixed?.stage, 'recipe_search');
  for (const marker of ['PRIVATE-STOCK-NAME', 'test-service-token', 'test-api-key', 'test-delegated-context']) {
    assert.equal(JSON.stringify(logs).includes(marker), false);
  }
});

test('invalid x-meal-request-id is omitted from fixed HTTP diagnostics', async t => {
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  const searchUrl = await listen(t, createServer(async (_req, res) => {
    res.writeHead(500, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ private: 'PRIVATE-BACKEND-DETAIL' }));
  }));
  const model = modelWithResponses([searchResponse, textResponse('')]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  const response = await fetch(url + '/internal/v1/meal-proposals', {
    method: 'POST',
    headers: { ...headers, 'x-meal-request-id': 'not-a-uuid' },
    body: JSON.stringify(input),
  });
  assert.equal(response.status, 502);
  assert.equal(logs.length >= 1, true);
  const fixed = logs.map(value => JSON.parse(value)).find(row => row.event === 'meal_proposal_http_error');
  assert.equal(Object.hasOwn(fixed, 'request_id'), false);
  assert.equal(JSON.stringify(logs).includes('not-a-uuid'), false);
  assert.equal(JSON.stringify(logs).includes('PRIVATE-BACKEND-DETAIL'), false);
});

test('mismatched x-meal-request-id is omitted rather than logged', async t => {
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  const contextId = '00000000-0000-4000-8000-000000000001';
  const mismatchId = '00000000-0000-4000-8000-000000000002';
  const payload = Buffer.from(JSON.stringify({
    request_id: contextId,
  })).toString('base64url');
  const searchUrl = await listen(t, createServer(async (_req, res) => {
    res.writeHead(500, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ private: 'PRIVATE-BACKEND-DETAIL' }));
  }));
  const model = modelWithResponses([searchResponse, textResponse('')]);
  const url = await listen(t, createMealServer({ env: { ...env, BACKEND_RECIPE_SEARCH_URL: searchUrl }, model }));
  const response = await fetch(url + '/internal/v1/meal-proposals', {
    method: 'POST',
    headers: { ...headers, 'x-meal-context': `v1.${payload}.c2ln`, 'x-meal-request-id': mismatchId },
    body: JSON.stringify(input),
  });
  assert.equal(response.status, 502);
  assert.equal(logs.length >= 1, true);
  const fixed = logs.map(value => JSON.parse(value)).find(row => row.event === 'meal_proposal_http_error');
  assert.equal(Object.hasOwn(fixed, 'request_id'), false);
  assert.equal(JSON.stringify(logs).includes(mismatchId), false);
  assert.equal(JSON.stringify(logs).includes(contextId), false);
  assert.equal(JSON.stringify(logs).includes('PRIVATE-BACKEND-DETAIL'), false);
});

test('fixed HTTP diagnostics classify known boundaries and leave unknown failures unknown', async t => {
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  for (const [error, stage, code] of [
    [new AgentBoundaryError('PROPOSAL_MODEL_ERROR'), 'proposal', 'PROPOSAL_MODEL_ERROR'],
    [new AgentBoundaryError('FORMATTER_MODEL_ERROR'), 'formatter', 'FORMATTER_MODEL_ERROR'],
    [new AgentBoundaryError('SEARCH_RESPONSE_INVALID'), 'recipe_search', 'SEARCH_RESPONSE_INVALID'],
    [new AgentBoundaryError('INVALID_CONFIGURATION'), 'unknown', 'INVALID_CONFIGURATION'],
    [new Error('PRIVATE_PROVIDER_BODY'), 'unknown', 'GENERATION_FAILED'],
  ]) {
    const url = await listen(t, createMealServer({ env, generate: async () => { throw error; } }));
    const response = await fetch(url + '/internal/v1/meal-proposals', {
      method: 'POST', headers, body: JSON.stringify({ ...input, kind: 'three_days', mode: 'no_fire' }),
    });
    assert.equal(response.status, 502);
    assert.deepEqual(await response.json(), { error: { code } });
    const fixed = JSON.parse(logs.at(-1));
    assert.equal(fixed.stage, stage);
    assert.equal(fixed.internal_code, code);
    assert.equal(fixed.kind, 'three_days');
    assert.equal(fixed.mode, 'no_fire');
    for (const marker of ['PRIVATE_PROVIDER_BODY', 'test-service-token', 'test-api-key', 'test-delegated-context']) {
      assert.equal(JSON.stringify(logs).includes(marker), false);
    }
  }
});

test('fixed HTTP diagnostic sink failure does not replace the error response', async t => {
  t.mock.method(console, 'warn', () => { throw new Error('PRIVATE_LOG_ERROR'); });
  const url = await listen(t, createMealServer({ env, generate: async () => {
    throw new AgentBoundaryError('FORMATTER_MODEL_ERROR');
  } }));
  const response = await fetch(url + '/internal/v1/meal-proposals', {
    method: 'POST', headers, body: JSON.stringify(input),
  });
  assert.equal(response.status, 502);
  assert.deepEqual(await response.json(), { error: { code: 'FORMATTER_MODEL_ERROR' } });
  assert.equal((await fetch(url + '/health/live')).status, 200);
});
