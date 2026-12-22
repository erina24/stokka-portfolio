// Opt-in Docker Desktop transport check, NOT a production HTTP server or auth scheme.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { z } from 'zod';
import { generateProposal } from '../src/proposal.mjs';
import { createSearchClient } from '../src/search.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';

const image = process.argv[2];
if (!image || image.startsWith('-')) throw new Error('Pass an existing Python backend test image name');
const servers = [];
const models = [];
async function listen(handler) {
  const server = createServer(handler);
  servers.push(server);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return server.address().port;
}
async function body(req) {
  let value = '';
  for await (const chunk of req) value += chunk;
  return JSON.parse(value);
}
function json(res, value, status = 200) {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(value));
}
try {
  const searchPort = await listen(async (req, res) => {
    assert.equal(req.headers['x-test-search'], 'test-search-context');
    const input = await body(req);
    if (input.scenario === 'failure') return json(res, {}, 503);
    json(res, { recipes: input.scenario === 'none' ? [] : [{ id: '9007199254740993',
      name: '登録料理テスト', amount: '0.01', note: null }] });
  });
  const search = createSearchClient({ endpoint: `http://127.0.0.1:${searchPort}/fixture`,
    timeoutMs: 1000, maxResponseBytes: 4096, decodeResponse: value => value });
  const schema = z.object({ picks: z.array(z.object({ recipe_id: z.string() }).strict()),
    note: z.null(), amount: z.string() }).strict();
  const agentPort = await listen(async (req, res) => {
    if (req.headers['x-test-bridge'] !== 'test-bridge-context') return json(res, {}, 401);
    try {
      const input = await body(req);
      const proposal = { picks: input.scenario === 'none' ? [] : [{ recipe_id: '9007199254740993' }],
        note: null, amount: '0.01' };
      const text = JSON.stringify(proposal);
      const model = modelWithResponses([searchResponse, textResponse(text), textResponse(text)]);
      models.push(model);
      const result = await generateProposal({ input: { task: 'fixture' }, schema, model,
        maxSteps: 3, maxOutputTokens: 1024,
        selectIds: value => ({ mainIds: value.picks.map(p => p.recipe_id), alternativeIds: [] }),
        search: () => search({ payload: input, headers: { 'X-Test-Search': 'test-search-context' } }),
      });
      json(res, result);
    } catch { json(res, { test_error: 'UPSTREAM_FAILED' }, 502); }
  });
  const modulePath = fileURLToPath(new URL('../../backend/services/mastra_client.py', import.meta.url));
  const deadlinePath = fileURLToPath(new URL('../../backend/core/meal_deadline.py', import.meta.url));
  const python = `
import os
from services.mastra_client import MastraHttpClient, MastraHttpError
client = MastraHttpClient(os.environ['BRIDGE_TEST_URL'], timeout_seconds=10, max_response_bytes=20000)
for scenario in ('normal', 'none'):
    result = client.post_json({'scenario': scenario}, headers={'X-Test-Bridge': 'test-bridge-context'})
    assert result['search']['completedCalls'] == 1
    assert result['readyForDomainValidation'] is True
    assert result['domainValidation'] == 'pending'
    assert result['formatted']['amount'] == '0.01'
    assert result['formatted']['note'] is None
    assert result['search']['recipeIds'] == ([] if scenario == 'none' else ['9007199254740993'])
try:
    client.post_json({'scenario': 'failure'}, headers={'X-Test-Bridge': 'test-bridge-context'})
except MastraHttpError as error:
    assert error.status_code == 502
else:
    raise AssertionError('search failure must not become normal no-candidates')
print('Python transport -> Node Agents -> search stub: 3 scenarios passed')
`;
  const { stdout } = await promisify(execFile)('docker', ['run', '--rm',
    '--mount', `type=bind,source=${modulePath},target=/app/services/mastra_client.py,readonly`,
    '--mount', `type=bind,source=${deadlinePath},target=/app/core/meal_deadline.py,readonly`,
    '-e', 'PYTHONDONTWRITEBYTECODE=1', '-e', `BRIDGE_TEST_URL=http://host.docker.internal:${agentPort}/fixture`,
    image, 'python', '-c', python], { timeout: 60000, maxBuffer: 100000 });
  for (const model of models) {
    const prompts = JSON.stringify(model.calls);
    assert.ok(!prompts.includes('test-search-context'));
    assert.ok(!prompts.includes('test-bridge-context'));
  }
  process.stdout.write(stdout);
} finally {
  await Promise.all(servers.map(server => new Promise(resolve => {
    server.close(resolve); server.closeAllConnections();
  })));
}
