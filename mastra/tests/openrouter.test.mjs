// Exercise the pinned SDK's real model router without contacting a provider.
import assert from 'node:assert/strict';
import test from 'node:test';
import { z } from 'zod';
import { generateProposal, DEFAULT_MODEL } from '../src/proposal.mjs';

test('configured OpenRouter model uses its API key only as transport authentication', async t => {
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (input, init) => {
    const request = new Request(input, init);
    requests.push({ url: request.url, authorized: request.headers.get('authorization') === 'Bearer test-api-key',
      bodyContainsKey: (await request.clone().text()).includes('test-api-key') });
    throw new Error('synthetic provider failure');
  });
  await assert.rejects(generateProposal({ input: { task: 'test only' }, search: async () => ({ recipes: [] }),
    schema: z.object({ selections: z.array(z.string()) }).strict(),
    selectIds: () => ({ mainIds: [], alternativeIds: [] }),
    model: { id: DEFAULT_MODEL, apiKey: 'test-api-key' }, maxSteps: 3, maxOutputTokens: 100,
  }), error => error.code === 'PROPOSAL_MODEL_ERROR' && !error.message.includes('test-api-key'));
  assert.ok(requests.some(r => r.url.startsWith('https://openrouter.ai/') && r.authorized));
  assert.ok(requests.every(r => !r.bodyContainsKey));
});
