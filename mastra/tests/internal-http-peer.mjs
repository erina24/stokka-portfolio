// Test-only process: production HTTP/Agent/Tool with a synthetic model provider.
// Never imported by src/start.mjs. No OpenRouter API call.
import { createMealServer } from '../src/server.mjs';
import { generateProposal } from '../src/proposal.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';

const server = createMealServer({ generate: async options => {
  let proposal;
  const model = modelWithResponses([searchResponse, call => {
    const part = call.prompt.flatMap(message => Array.isArray(message.content) ? message.content : [])
      .find(value => value.type === 'tool-result');
    const result = part?.output?.value;
    const id = result?.candidate_ids?.[0];
    if (!Array.isArray(result?.candidate_ids)) throw new Error('Missing test Tool result');
    proposal = { selections: id ? [{ recipe_id: id, reason: 'Test model selects returned DB candidate', alternatives: [] }] : [] };
    return textResponse('```json\n' + JSON.stringify(proposal) + '\n```');
  }, () => textResponse(JSON.stringify(proposal))]);
  const output = await generateProposal({ ...options, model });
  // Test assertions, no prompt dumps. A marker in these fields must never reach either Agent.
  const prompts = JSON.stringify(model.calls);
  for (const marker of ['test-signing-key', 'test-service-token', 'private-N', 'private-user-uid']) {
    if (prompts.includes(marker)) throw new Error('Private test marker reached model');
  }
  return output;
} });
server.listen(Number(process.env.PORT ?? '4111'), '0.0.0.0');
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => {
  server.abortRequests(); server.close(); server.closeAllConnections();
});
