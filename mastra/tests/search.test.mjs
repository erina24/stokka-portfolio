import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createSearchClient, createSearchTool } from '../src/search.mjs';

const result = { candidate_ids: ['9007199254740993'], recipes: [{ id: '9007199254740993', amount: '0.01', note: null }] };

async function server(t, handler) {
  const http = createServer(handler);
  http.listen(0, '127.0.0.1');
  await once(http, 'listening');
  t.after(() => new Promise(resolve => { http.close(resolve); http.closeAllConnections(); }));
  return `http://127.0.0.1:${http.address().port}/test-search`;
}

function client(endpoint, options = {}) {
  return createSearchClient({ endpoint, timeoutMs: 1000, maxResponseBytes: 4096,
    decodeResponse: value => value, ...options });
}

test('actual HTTP search preserves string IDs, Decimal strings, null and request-local headers', async t => {
  const seen = [];
  const endpoint = await server(t, async (req, res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    seen.push({ method: req.method, token: req.headers['x-test-context'], body: JSON.parse(body) });
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(result));
  });
  const search = client(endpoint);
  const [a, b] = await Promise.all(['a', 'b'].map(token => search({ payload: { scope: token },
    headers: { 'X-Test-Context': token } })));
  assert.deepEqual(a, result);
  assert.deepEqual(b, result);
  assert.deepEqual(seen.sort((x, y) => x.token.localeCompare(y.token)), [
    { method: 'POST', token: 'a', body: { scope: 'a' } },
    { method: 'POST', token: 'b', body: { scope: 'b' } },
  ]);
});

test('successful no candidates is distinct from HTTP or decoding failure', async t => {
  const endpoint = await server(t, (req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end('{"candidate_ids":[],"recipes":[]}');
  });
  assert.deepEqual(await client(endpoint)({ payload: {} }), { candidate_ids: [], recipes: [] });
  const tool = createSearchTool(async () => ({ candidate_ids: [], recipes: [] }));
  assert.deepEqual(await tool.tool.execute({}), { candidate_ids: [], recipes: [] });
  assert.deepEqual(tool.snapshot(), { calls: 1, completedCalls: 1, recipeIds: [], candidateIds: [], error: null });
});

test('HTTP failure and redirects are sanitized and never retried/followed', async t => {
  for (const status of [302, 401, 500, 503]) {
    let count = 0;
    const endpoint = await server(t, (req, res) => {
      count++;
      res.writeHead(status, { Location: '/private' });
      res.end('test-private-response');
    });
    await assert.rejects(client(endpoint)({ payload: {} }), error => {
      assert.equal(error.code, 'SEARCH_HTTP_ERROR');
      assert.equal(error.statusCode, status);
      assert.ok(!String(error).includes('test-private'));
      return true;
    });
    assert.equal(count, 1);
  }
});

test('invalid JSON, recipe IDs, content type and size are response errors', async t => {
  for (const [type, body] of [['text/plain', '{}'], ['application/json', '{'],
    ['application/json', '{"recipes":[{"id":123}]}'], ['application/json', '{}'],
    ['application/json', 'x'.repeat(5000)]]) {
    const endpoint = await server(t, (req, res) => {
      res.writeHead(200, { 'Content-Type': type }); res.end(body);
    });
    await assert.rejects(client(endpoint)({ payload: {} }), { code: 'SEARCH_RESPONSE_INVALID' });
  }
});

test('timeout and cancellation never become empty search results', async t => {
  const endpoint = await server(t, () => {});
  await assert.rejects(client(endpoint, { timeoutMs: 10 })({ payload: {} }), { code: 'SEARCH_TIMEOUT' });
  const controller = new AbortController(); controller.abort();
  await assert.rejects(client(endpoint)({ payload: {}, signal: controller.signal }), { code: 'SEARCH_CANCELLED' });
});

test('incomplete HTTP bodies and invalid UTF-8 are not accepted as successful JSON', async t => {
  const shortBody = '{"recipes":[]}';
  const incomplete = await server(t, (req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json', Connection: 'close',
      'Content-Length': Buffer.byteLength(shortBody) + 10 });
    res.end(shortBody);
  });
  await assert.rejects(client(incomplete)({ payload: {} }), { code: 'SEARCH_UNAVAILABLE' });
  const invalidUtf8 = await server(t, (req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(Buffer.from([0xff]));
  });
  await assert.rejects(client(invalidUtf8)({ payload: {} }), { code: 'SEARCH_RESPONSE_INVALID' });
});

test('configuration and credentials must not be taken from Tool input', async () => {
  for (const endpoint of ['file:///tmp/test', 'http://user:secret@example.test/', 'http://example.test/?secret=test']) {
    assert.throws(() => client(endpoint), { code: 'INVALID_CONFIGURATION' });
  }
  const search = client('http://127.0.0.1:1');
  for (const headers of [{ 'X-Test': 'bad\r\nvalue' }, { 'X-Test': 'a', 'x-test': 'b' },
    { Host: 'example.test' }]) {
    await assert.rejects(search({ payload: {}, headers }), { code: 'INVALID_SEARCH_REQUEST' });
  }
  const tool = createSearchTool(async () => result);
  const bad = tool.tool.inputSchema.safeParse({ household_id: 'other', endpoint: 'test' });
  assert.equal(bad.success, false);
  assert.equal(tool.snapshot().calls, 0);
});

test('tool errors are sticky even when the model calls search again', async () => {
  let calls = 0;
  const tool = createSearchTool(async () => {
    if (++calls === 1) throw new Error('test-private-credential');
    return result;
  });
  await assert.rejects(tool.tool.execute({}), error => !String(error).includes('test-private'));
  await tool.tool.execute({});
  assert.equal(tool.snapshot().error, 'SEARCH_UNAVAILABLE');
  assert.deepEqual(tool.snapshot().recipeIds, ['9007199254740993']);
});

test('search tool explains that a candidate only has a partial stock match', () => {
  const tool = createSearchTool(async () => result);
  assert.match(tool.tool.description, /1つ以上一致/);
  assert.match(tool.tool.description, /全材料.*数量.*保証しません/);
  assert.equal(tool.tool.inputSchema.safeParse({}).success, true);
  assert.equal(tool.tool.inputSchema.safeParse({ stock_subcategory_codes: ['canned_fish'] }).success, false);
});

test('model Tool result removes seed codes while preserving DB identity and registered facts', async () => {
  const raw = {
    candidate_ids: ['6', '8'],
    recipes: [
      { id: '6', code: 'R005', name: '非常用パンと野菜ジュース', cook_minutes: 1,
        ingredients: [{ name: '非常用パン', amount: '1.00', unit_code: 'can' }],
      tags: [{ code: 'rice', kind: 'ingredient', group_code: 'snacks_other' }], note: null },
      { id: '8', code: 'R007', name: '玉子がゆ', cook_minutes: 10,
        ingredients: [{ name: 'レトルトおかゆ', amount: '1.00', unit_code: 'bag' }], note: '表示を確認' },
      { id: '9223372036854775807', code: 'R900', name: '代替料理', amount: null },
    ],
    alternative_relations: [{ recipe_id: '6', alternative_recipe_id: '9223372036854775807', dislike_tag_code: 'rice' }],
  };
  const before = structuredClone(raw);
  const tool = createSearchTool(async () => raw);
  const result = await tool.tool.execute({});
  assert.deepEqual(result.recipes, [
    { id: '6', selectable_as_main: true, name: '非常用パンと野菜ジュース', cook_minutes: 1,
      ingredients: [{ name: '非常用パン', amount: '1.00', unit_code: 'can' }],
      tags: [{ code: 'rice', kind: 'ingredient', group_code: 'snacks_other' }], note: null },
    { id: '8', selectable_as_main: true, name: '玉子がゆ', cook_minutes: 10,
      ingredients: [{ name: 'レトルトおかゆ', amount: '1.00', unit_code: 'bag' }], note: '表示を確認' },
    { id: '9223372036854775807', selectable_as_main: false, name: '代替料理', amount: null },
  ]);
  assert.deepEqual(result.candidate_ids, before.candidate_ids);
  assert.deepEqual(result.alternative_relations, before.alternative_relations);
  assert.deepEqual(tool.snapshot().recipeIds, ['6', '8', '9223372036854775807']);
  assert.deepEqual(raw, before); // The Backend response/ledger input is never edited.
});
