import { test } from 'node:test';
import assert from 'node:assert/strict';
import { z } from 'zod';
import { generateProposal } from '../src/proposal.mjs';
import { proposalSchema, planProposalSchema, selectIds as selectProposalIds } from '../src/contract.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';

const schema = z.object({ picks: z.array(z.object({ recipe_id: z.string(),
  alternative_recipe_ids: z.array(z.string()) }).strict()) }).strict();
const output = { picks: [{ recipe_id: '1', alternative_recipe_ids: ['2'] }] };
const selectIds = data => ({ mainIds: data.picks.map(p => p.recipe_id),
  alternativeIds: data.picks.flatMap(p => p.alternative_recipe_ids) });
const recipeData = { candidate_ids: ['1'], recipes: [{ id: '1', name: 'テスト登録料理' }, { id: '2', name: 'テスト代替料理' }] };
const options = { schema, selectIds, input: { mode: 'test-only' }, maxSteps: 3, maxOutputTokens: 1024 };

test('real Mastra Agents execute Tool, then format with schema and no second Tool', async () => {
  const original = JSON.stringify(output);
  const model = modelWithResponses([searchResponse, textResponse(original), textResponse(original)]);
  let searches = 0;
  const result = await generateProposal({ ...options, model, search: async () => { searches++; return recipeData; } });
  assert.equal(searches, 1);
  assert.equal(result.search.completedCalls, 1);
  assert.deepEqual(result.search.recipeIds, ['1', '2']);
  assert.equal(result.stage1.text, original);
  assert.equal(result.stage2.text, original);
  assert.deepEqual(result.formatted, output);
  assert.equal(result.validation.schemaValid, true);
  assert.equal(result.validation.idsValid, true);
  assert.equal(result.validation.contentPreservation, 'passed');
  assert.equal(result.readyForDomainValidation, true);
  assert.equal(result.domainValidation, 'pending');
  assert.ok(model.calls[0].tools.some(t => t.name === 'searchRecipes'));
  assert.notEqual(model.calls[0].responseFormat?.type, 'json');
  assert.equal(model.calls.at(-1).responseFormat.type, 'json');
  assert.equal(model.calls.at(-1).tools?.length ?? 0, 0);
});

test('Tool not called cannot be reported as valid no candidates', async () => {
  const model = modelWithResponses([textResponse('{"picks":[]}')]);
  await assert.rejects(generateProposal({ ...options, model, search: async () => recipeData }),
    { code: 'TOOL_NOT_EXECUTED' });
  assert.equal(model.calls.length, 1);
});

test('successful empty search is recorded without pretending a model failure is empty', async () => {
  const original = '{"picks":[]}';
  const model = modelWithResponses([searchResponse, textResponse(original), textResponse(original)]);
  const result = await generateProposal({ ...options, model, search: async () => ({ candidate_ids: [], recipes: [] }) });
  assert.equal(result.search.completedCalls, 1);
  assert.deepEqual(result.search.recipeIds, []);
  assert.equal(result.validation.idsValid, true);
  assert.equal(result.domainValidation, 'pending');
});

test('search error remains an error even if Mastra turns it into a Tool error message', async () => {
  const model = modelWithResponses([searchResponse, textResponse('{"picks":[]}')]);
  await assert.rejects(generateProposal({ ...options, model,
    search: async () => { throw new Error('test-private-address-and-key'); } }), error => {
    assert.equal(error.code, 'SEARCH_UNAVAILABLE');
    assert.ok(!String(error).includes('test-private'));
    return true;
  });
  assert.ok(model.calls.length <= 2);
});

test('prose stage1 reaches stage2; exact content preservation remains unverified', async () => {
  const raw = '登録料理1を候補にする。材料量は未計算。';
  const model = modelWithResponses([searchResponse, textResponse(raw), textResponse(JSON.stringify(output))]);
  const result = await generateProposal({ ...options, model, search: async () => recipeData });
  assert.equal(result.stage1.text, raw);
  assert.equal(result.validation.schemaValid, true);
  assert.equal(result.validation.contentPreservation, 'unverified');
  assert.equal(result.readyForDomainValidation, false);
});

test('formatting must not add/delete/correct source content or repair unregistered IDs', async () => {
  for (const source of [{}, { picks: [] }, { picks: [{ recipe_id: '999', alternative_recipe_ids: ['2'] }] }]) {
    const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(source)),
      textResponse(JSON.stringify(output))]);
    const result = await generateProposal({ ...options, model, search: async () => recipeData });
    assert.equal(result.validation.contentPreservation, 'failed');
    assert.equal(result.readyForDomainValidation, false);
    assert.equal(result.stage1.text, JSON.stringify(source));
  }
});

test('truncated responses are not accepted as completed generation', async () => {
  const original = JSON.stringify(output);
  const model = modelWithResponses([searchResponse, textResponse(original), textResponse(original, 'length')]);
  const result = await generateProposal({ ...options, model, search: async () => recipeData });
  assert.equal(result.validation.stagesComplete, false);
  assert.equal(result.readyForDomainValidation, false);
});

test('formatter schema failure and unregistered IDs are reported without repair', async () => {
  for (const text of ['{}', '{"picks":[{"recipe_id":"999","alternative_recipe_ids":[]}]}']) {
    const model = modelWithResponses([searchResponse, textResponse(text), textResponse(text)]);
    const result = await generateProposal({ ...options, model, search: async () => recipeData });
    assert.equal(result.stage2.text, text);
    assert.equal(result.readyForDomainValidation, false);
    if (text === '{}') assert.equal(result.validation.schemaValid, false);
    else assert.equal(result.validation.idsValid, false);
  }
});

test('invalid Agent model configuration is rejected through a safe boundary error', async () => {
  await assert.rejects(generateProposal({ ...options, model: null, search: async () => recipeData }),
    error => typeof error.code === 'string' && !String(error).includes('apiKey'));
});

test('parallel requests cannot reuse another request\'s retrieved IDs or context', async () => {
  const results = await Promise.all(['11', '22'].map(async id => {
    const value = { picks: [{ recipe_id: id, alternative_recipe_ids: [] }] };
    const raw = JSON.stringify(value);
    const model = modelWithResponses([searchResponse, textResponse(raw), textResponse(raw)]);
    const result = await generateProposal({ ...options, input: { member_ids: ['test-member-' + id] }, model,
      search: async () => ({ candidate_ids: [id], recipes: [{ id }] }) });
    assert.deepEqual(result.search.recipeIds, [id]);
    assert.ok(!JSON.stringify(model.calls).includes('test-member-' + (id === '11' ? '22' : '11')));
    return result;
  }));
  assert.ok(results.every(r => r.readyForDomainValidation));
});

test('model exceptions are sanitized, not logged and not silently retried', async t => {
  const errorLog = t.mock.method(console, 'error', () => {});
  const model = modelWithResponses([new Error('test-private-model-key')]);
  await assert.rejects(generateProposal({ ...options, model, search: async () => recipeData }), error => {
    assert.equal(error.code, 'PROPOSAL_MODEL_ERROR');
    assert.ok(!String(error).includes('test-private'));
    return true;
  });
  assert.equal(model.calls.length, 1);
  assert.equal(errorLog.mock.callCount(), 0);
});

test('already cancelled generation does not run models or search', async () => {
  const controller = new AbortController(); controller.abort();
  const model = modelWithResponses([searchResponse]);
  let searches = 0;
  await assert.rejects(generateProposal({ ...options, model, signal: controller.signal,
    search: async () => { searches++; return recipeData; } }), { code: 'GENERATION_CANCELLED' });
  assert.equal(model.calls.length, 0);
  assert.equal(searches, 0);
});

test('cancellation after Tool completion is not misclassified as invalid output', async () => {
  const controller = new AbortController();
  const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(output))]);
  await assert.rejects(generateProposal({ ...options, model, signal: controller.signal,
    search: async () => { controller.abort(); return recipeData; } }), { code: 'GENERATION_CANCELLED' });
});

test('formatter exceptions are sanitized and never logged as raw SDK errors', async t => {
  const errorLog = t.mock.method(console, 'error', () => {});
  const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(output)),
    new Error('test-private-formatter-key')]);
  await assert.rejects(generateProposal({ ...options, model, search: async () => recipeData }), error => {
    assert.equal(error.code, 'FORMATTER_MODEL_ERROR');
    assert.ok(!String(error).includes('test-private'));
    return true;
  });
  assert.equal(errorLog.mock.callCount(), 0);
  assert.equal(model.calls.length, 3);
});

test('cancellation during formatting cannot return an apparently valid proposal', async () => {
  const controller = new AbortController();
  const original = JSON.stringify(output);
  const model = modelWithResponses([searchResponse, textResponse(original), textResponse(original)]);
  for (const method of ['doGenerate', 'doStream']) {
    const original = model[method].bind(model);
    model[method] = async options => {
      if (model.calls.length === 2) controller.abort();
      return original(options);
    };
  }
  await assert.rejects(generateProposal({ ...options, model, signal: controller.signal,
    search: async () => recipeData }), { code: 'GENERATION_CANCELLED' });
});

test('missing proposal logs only bounded diagnostic metadata for today and three days', async t => {
  const logs = [];
  t.mock.method(console, 'warn', (...args) => logs.push(args));
  for (const kind of ['today', 'three_days']) {
    for (const [variant, response] of [
      ['empty', textResponse('')], ['whitespace', textResponse(' \n\t ')],
      ['length', textResponse('', 'length')],
      ['reasoning', { content: [{ type: 'reasoning', text: 'PRIVATE-REASONING' }], finishReason: 'stop' }],
    ]) {
      logs.length = 0;
      const model = modelWithResponses([searchResponse, response]);
      await assert.rejects(generateProposal({ ...options, input: { kind, prompt: 'PRIVATE-PROMPT' }, model,
        search: async () => ({ candidate_ids: ['1'], recipes: [{ id: '1', name: 'PRIVATE-FOOD-NAME' }] }) }),
      { code: 'PROPOSAL_TEXT_MISSING' });
      assert.equal(model.calls.length, 2, variant); // Formatter never runs.
      assert.equal(logs.length, 1, variant);
      assert.equal(logs[0].length, 1);
      const row = JSON.parse(logs[0][0]);
      assert.deepEqual(Object.keys(row).sort(), ['event', 'stage', 'source', 'kind', 'reasoning_characters', 'finish_reason',
        'text_characters', 'step_count', 'tool_calls', 'completed_tool_calls', 'max_steps',
        'max_output_tokens', 'output_tokens', 'total_output_tokens', 'steps'].sort());
      assert.equal(row.event, 'meal_proposal_text_missing');
      assert.equal(row.source, 'mastra_sdk');
      assert.equal(row.stage, 'proposal');
      assert.equal(row.kind, kind);
      assert.equal(row.reasoning_characters > 0, variant === 'reasoning');
      assert.equal(row.finish_reason, variant === 'length' ? 'length' : 'stop');
      assert.equal(row.text_characters, variant === 'whitespace' ? 4 : 0);
      assert.equal(row.step_count, 2);
      assert.equal(row.tool_calls, 1);
      assert.equal(row.completed_tool_calls, 1);
      assert.equal(row.max_steps, options.maxSteps);
      assert.equal(row.max_output_tokens, options.maxOutputTokens);
      assert.equal(row.total_output_tokens, 2);
      assert.equal(row.output_tokens, 2); // Pinned SDK usage aggregates both steps.
      assert.equal(row.steps[1].output_tokens, 1);
      assert.equal(row.steps.length, 2);
      assert.equal(row.steps[0].tool_results, 1);
      assert.equal(row.steps[1].finish_reason, row.finish_reason);
      assert.equal(logs[0][0].includes('PRIVATE-'), false);
    }
  }
});

test('missing proposal diagnostics sanitize unexpected SDK metadata', async t => {
  const { Agent } = await import('@mastra/core/agent');
  const original = Agent.prototype.generate;
  const logs = [];
  t.mock.method(console, 'warn', value => logs.push(value));
  t.mock.method(Agent.prototype, 'generate', async function (...args) {
    const result = await original.apply(this, args);
    return { ...result, finishReason: 'PRIVATE-FINISH', request: { body: 'PRIVATE-REQUEST' },
      response: { body: 'PRIVATE-RESPONSE' }, warnings: ['PRIVATE-WARNING'],
      usage: { outputTokens: 'PRIVATE-TOKEN-COUNT' }, totalUsage: { outputTokens: NaN },
      steps: Array.from({ length: 30 }, () => ({ text: '', finishReason: 'PRIVATE-STEP',
        usage: { outputTokens: -1 }, toolCalls: [], toolResults: [], private: 'PRIVATE-DATA' })) };
  });
  await assert.rejects(generateProposal({ ...options, input: null,
    model: modelWithResponses([searchResponse, textResponse('')]), search: async () => recipeData }),
  { code: 'PROPOSAL_TEXT_MISSING' });
  const row = JSON.parse(logs[0]);
  assert.equal(row.finish_reason, 'unknown');
  assert.equal(row.kind, 'unknown');
  assert.equal(row.step_count, 30);
  assert.equal(row.steps.length, 10);
  assert.equal(row.output_tokens, null);
  assert.equal(row.total_output_tokens, null);
  assert.equal(row.steps[0].output_tokens, null);
  assert.equal(logs[0].includes('PRIVATE-'), false);
});

test('diagnostic sink failure cannot replace empty proposal rejection', async t => {
  t.mock.method(console, 'warn', () => { throw new Error('PRIVATE-LOG-SINK'); });
  const model = modelWithResponses([searchResponse, textResponse('')]);
  await assert.rejects(generateProposal({ ...options, model, search: async () => recipeData }),
    error => error.code === 'PROPOSAL_TEXT_MISSING' && !String(error).includes('PRIVATE-'));
  assert.equal(model.calls.length, 2);
});

test('successful proposal does not emit missing-text diagnostics', async t => {
  const warn = t.mock.method(console, 'warn', () => {});
  const body = JSON.stringify(output);
  const result = await generateProposal({ ...options, search: async () => recipeData,
    model: modelWithResponses([searchResponse, textResponse(body), textResponse(body)]) });
  assert.equal(result.readyForDomainValidation, true);
  assert.equal(warn.mock.callCount(), 0);
});

test('both proposal kinds receive paired DB IDs and names without seed codes, then preserve the explanation', async () => {
  for (const kind of ['today', 'three_days']) {
    // Initial TC02 contained the DB id 6/code R005 and id 8/code R007.
    // Synthetic provider below copies facts from the actual Tool message; this
    // verifies transport/identity, not the quality of an uncalled real model.
    const raw = { candidate_ids: ['6', '8'], recipes: [
      { id: '6', code: 'R005', name: '非常用パンと野菜ジュース', cook_minutes: 1 },
      { id: '8', code: 'R007', name: '玉子がゆ', cook_minutes: 10 },
    ], alternative_relations: [] };
    const before = structuredClone(raw);
    let proposal;
    const model = modelWithResponses([searchResponse, call => {
      const part = call.prompt.flatMap(message => Array.isArray(message.content) ? message.content : [])
        .find(value => value.type === 'tool-result');
      const data = part.output.value;
      assert.deepEqual(data.candidate_ids, ['6', '8']);
      assert.ok(data.recipes.every(recipe => !Object.hasOwn(recipe, 'code')));
      proposal = { selections: data.candidate_ids.map((recipeId, index) => {
        const recipe = data.recipes.find(recipe => recipe.id === recipeId);
        return { recipe_id: recipe.id, reason: `${recipe.name}：登録の調理時間は${recipe.cook_minutes}分です。`,
          alternatives: [], ...(kind === 'three_days' ? { day: 1, meal: index === 0 ? 'breakfast' : 'lunch' } : {}) };
      }) };
      return textResponse(JSON.stringify(proposal));
    }, () => textResponse(JSON.stringify(proposal))]);
    const result = await generateProposal({
      input: { kind, mode: 'normal', members: [], stocks: [], cooking_time_minutes: 30 },
      schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
      model, search: async () => raw, maxSteps: 3, maxOutputTokens: 1024,
    });
    assert.equal(result.readyForDomainValidation, true);
    assert.deepEqual(result.formatted, proposal);
    assert.equal(result.formatted.selections[0].recipe_id, '6');
    assert.equal(result.formatted.selections[0].reason, '非常用パンと野菜ジュース：登録の調理時間は1分です。');
    assert.equal(result.formatted.selections[1].recipe_id, '8');
    assert.equal(result.formatted.selections[1].reason, '玉子がゆ：登録の調理時間は10分です。');
    assert.equal(result.stage1.text, JSON.stringify(proposal));
    assert.equal(result.stage2.text, result.stage1.text);
    assert.equal(result.validation.contentPreservation, 'passed');
    assert.deepEqual(result.search.recipeIds, ['6', '8']);
    assert.deepEqual(raw, before);
    assert.equal(model.calls.length, 3);
  }
});

test('a seed-code number is never accepted as the retrieved DB ID or repaired by formatting', async () => {
  const wrong = { selections: [{ recipe_id: '5', reason: '非常用パンと野菜ジュース', alternatives: [] }] };
  const text = JSON.stringify(wrong);
  const model = modelWithResponses([searchResponse, textResponse(text), textResponse(text)]);
  const result = await generateProposal({ ...options, schema: proposalSchema, selectIds: selectProposalIds,
    model, search: async () => ({ candidate_ids: ['6'], recipes: [{ id: '6', code: 'R005', name: '非常用パンと野菜ジュース' }] }) });
  assert.equal(result.validation.idsValid, false);
  assert.equal(result.readyForDomainValidation, false);
  assert.equal(result.stage1.text, text);
  assert.equal(result.stage2.text, text);
  assert.equal(result.formatted.selections[0].recipe_id, '5');
});

test('proposer receives evidence boundaries for partial stock matches, expiry and member-specific alternatives', async () => {
  const input = {
    kind: 'today', mode: 'normal', cooking_time_minutes: 30,
    members: [{ member_ref: 'm1', age_group: 'adult', portion: '1',
      dislikes: [{ kind: 'ingredient', name: '魚', tag_code: 'fish', group_code: 'protein' }] }],
    stocks: [
      { category_minor_code: 'canned_fish', quantity_type: 'count', quantity: 1, remaining_level: null,
        content_amount: null, content_unit: null, expires_on: '2026-12-10', expiry_type: 'best_before' },
      { category_minor_code: 'rice', quantity_type: 'count', quantity: 1, remaining_level: null,
        content_amount: null, content_unit: null, expires_on: '2027-01-01', expiry_type: 'best_before' },
    ],
  };
  const rawSearch = {
    candidate_ids: ['10', '20'],
    recipes: [
      { id: '10', code: 'R010', name: 'サバ缶とごはん',
        ingredients: [
          { id: '100', name: 'サバ缶', from_stock: true, category_major_code: 'fish',
            category_minor_code: 'canned_fish', amount: '2.00', unit_code: 'can' },
          { id: '101', name: 'ごはん', from_stock: true, category_major_code: 'staple',
            category_minor_code: 'rice', amount: '3.00', unit_code: 'bag' },
        ],
        tags: [{ code: 'fish', name: '魚', kind: 'ingredient', group_code: 'protein' }] },
      { id: '11', code: 'R011', name: '豆と野菜のごはん',
        ingredients: [{ id: '110', name: '豆', from_stock: true, category_major_code: 'protein',
          category_minor_code: 'beans', amount: '1.00', unit_code: 'can' }],
        tags: [{ code: 'beans', name: '豆', kind: 'ingredient', group_code: 'protein' }] },
      { id: '20', code: 'R020', name: '野菜ごはん',
        ingredients: [
          { id: '200', name: 'ごはん', from_stock: true, category_major_code: 'staple',
            category_minor_code: 'rice', amount: '1.00', unit_code: 'bag' },
          { id: '201', name: '鶏肉', from_stock: true, category_major_code: 'meat',
            category_minor_code: 'chicken', amount: '1.00', unit_code: 'can' },
        ],
        tags: [{ code: 'vegetables', name: '野菜', kind: 'ingredient', group_code: 'vegetables' }] },
      { id: '21', code: 'R021', name: '豆と根菜のごはん',
        ingredients: [{ id: '210', name: '豆', from_stock: true, category_major_code: 'protein',
          category_minor_code: 'beans', amount: '1.00', unit_code: 'can' }],
        tags: [{ code: 'beans', name: '豆', kind: 'ingredient', group_code: 'protein' }] },
    ],
    alternative_relations: [
      { recipe_id: '10', alternative_recipe_id: '11', dislike_tag_code: 'fish' },
      { recipe_id: '20', alternative_recipe_id: '21', dislike_tag_code: 'fish' },
    ],
  };
  const proposal = { selections: [
    { recipe_id: '10', reason: 'サバ缶とごはんの登録内容に沿った候補です。',
      alternatives: [{ recipe_id: '11' }] },
    { recipe_id: '20', reason: '野菜ごはんの登録内容に沿った候補です。', alternatives: [] },
  ] };
  const text = JSON.stringify(proposal);
  let observed;
  const model = modelWithResponses([searchResponse, call => {
    const tool = call.tools.find(value => value.name === 'searchRecipes');
    const toolResult = call.prompt.flatMap(message => Array.isArray(message.content) ? message.content : [])
      .find(value => value.type === 'tool-result').output.value;
    observed = {
      system: call.prompt.find(message => message.role === 'system').content,
      toolDescription: tool.description,
      toolInputSchema: tool.inputSchema,
      userText: JSON.stringify(call.prompt.find(message => message.role === 'user')),
      toolResult,
    };
    return textResponse(text);
  }, () => textResponse(text)]);

  const result = await generateProposal({
    input, schema: proposalSchema, selectIds: selectProposalIds, model,
    search: async () => rawSearch, maxSteps: 3, maxOutputTokens: 1024,
  });
  assert.equal(result.readyForDomainValidation, true);
  assert.deepEqual(result.formatted, proposal);
  assert.equal(result.stage1.text, text);
  assert.equal(result.stage2.text, text);
  assert.equal(result.validation.contentPreservation, 'passed');
  assert.ok(observed.system.includes('全材料や必要量'));
  assert.ok(observed.system.includes('在庫だけで作れる'));
  assert.ok(observed.system.includes('候補を除外せず'));
  assert.ok(observed.system.includes('expires_on'));
  assert.ok(observed.system.includes('from_stock'));
  assert.ok(observed.system.includes('category_minor_code'));
  assert.ok(observed.system.includes(
    '期限が近い同じ在庫を使う候補が複数なら代表候補を先に選び、別の期限が近い在庫を使う候補も考慮してください。',
  ));
  assert.ok(observed.system.includes('alternative_relations.dislike_tag_code'));
  assert.ok(observed.system.includes('alternatives: []'));
  assert.match(observed.toolDescription, /1つ以上一致/);
  assert.deepEqual(observed.toolInputSchema.properties, {});
  assert.ok(observed.userText.includes('2026-12-10'));
  assert.ok(observed.userText.includes('member_ref') && observed.userText.includes('m1'));
  assert.ok(observed.userText.includes('fish'));
  assert.deepEqual(observed.toolResult.candidate_ids, ['10', '20']);
  assert.ok(observed.toolResult.recipes.every(recipe => !Object.hasOwn(recipe, 'code')));
  assert.equal(observed.toolResult.recipes.find(recipe => recipe.id === '10').ingredients[0].category_minor_code,
    'canned_fish');
  assert.deepEqual(observed.toolResult.alternative_relations, [rawSearch.alternative_relations[0]]);
});

// These use the real SDK loop with a synthetic provider. They verify the
// instructions actually delivered and output preservation, not real-AI quality.
test('both kinds receive explicit empty-dislike and infant rules even when alternatives exist', async () => {
  for (const kind of ['today', 'three_days']) {
    for (const infantDislikes of [[], [{ kind: 'flavor', name: 'カレー', tag_code: 'curry', group_code: null }]]) {
      const input = { kind, mode: 'no_fire', cooking_time_minutes: 30, stocks: [], members: [
        { member_ref: 'm1', age_group: 'adult', portion: '1.0', dislikes: [] },
        { member_ref: 'm2', age_group: 'elementary', portion: '0.8', dislikes: [] },
        { member_ref: 'm3', age_group: 'infant', portion: '0.0', dislikes: infantDislikes },
      ] };
      const originalInput = structuredClone(input);
      const rawSearch = { candidate_ids: ['10'], recipes: [
        { id: '10', name: '登録カレーごはん', tags: [{ code: 'curry' }] },
        { id: '11', name: '登録代替ごはん', tags: [] },
      ], alternative_relations: [{ recipe_id: '10', alternative_recipe_id: '11', dislike_tag_code: 'curry' }] };
      const proposal = { selections: [{ recipe_id: '10', reason: '登録カレーごはんを通常食対象者に選びます。',
        alternatives: [], ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) }] };
      const text = JSON.stringify(proposal);
      let delivered;
      const model = modelWithResponses([searchResponse, call => {
        delivered = call.prompt.find(message => message.role === 'system').content;
        const user = JSON.parse(call.prompt.find(message => message.role === 'user').content[0].text);
        assert.deepEqual(user.input, input);
        const toolResult = call.prompt.flatMap(message => Array.isArray(message.content) ? message.content : [])
          .find(value => value.type === 'tool-result').output.value;
        assert.deepEqual(toolResult.alternative_relations, []);
        return textResponse(text);
      }, textResponse(text)]);
      const result = await generateProposal({ input,
        schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
        model, search: async () => rawSearch, maxSteps: 3, maxOutputTokens: 1024 });
      assert.ok(delivered.includes('通常食対象者は、age_groupがinfantではなくportionが正のメンバーです。'));
      assert.ok(delivered.includes('通常食対象者全員のdislikesが空配列の場合は、各候補・各食で必ずalternatives: []としてください。'));
      assert.ok(delivered.includes('alternative_relationsに登録があるだけでは代替を提案せず'));
      assert.ok(delivered.includes('選んだ主料理に苦手が一致する通常食対象者がいなければ、alternatives: []にしてください。'));
      assert.ok(delivered.includes('0〜2歳（age_group: infant）は、通常食・代替料理の割当対象外です。対象者・人数はPythonが確定します。'));
      assert.ok(delivered.includes('通常食を乳幼児向け・乳幼児も食べられると説明しないでください。'));
      assert.ok(delivered.includes('乳幼児への配慮は既存のミルク・離乳食の在庫表示と水の目安の扱いを維持し'));
      assert.ok(delivered.includes('数量・在庫割当・水の必要量は後段のPython計算です。'));
      assert.deepEqual(result.formatted, proposal);
      assert.equal(result.stage1.text, text);
      assert.equal(result.stage2.text, text);
      assert.equal(result.validation.contentPreservation, 'passed');
      assert.equal(result.readyForDomainValidation, true);
      assert.equal(result.domainValidation, 'pending');
      assert.deepEqual(input, originalInput);
    }
  }
});

test('matching dislikes identify only that normal-meal member and require a final recipient check', async () => {
  for (const kind of ['today', 'three_days']) {
    const dislike = { kind: 'ingredient', name: '魚', tag_code: 'fish', group_code: 'protein' };
    const input = { kind, mode: 'no_cooking_water', cooking_time_minutes: 30, stocks: [], members: [
      { member_ref: 'm1', age_group: 'adult', portion: '1.0', dislikes: [dislike] },
      { member_ref: 'm2', age_group: 'elementary', portion: '0.8', dislikes: [] },
      { member_ref: 'm3', age_group: 'infant', portion: '0.0', dislikes: [dislike] },
    ] };
    const rawSearch = { candidate_ids: ['10'], recipes: [
      { id: '10', name: '登録魚ごはん', tags: [{ code: 'fish' }] },
      { id: '11', name: '登録豆ごはん', tags: [{ code: 'beans' }] },
    ], alternative_relations: [{ recipe_id: '10', alternative_recipe_id: '11', dislike_tag_code: 'fish' }] };
    const proposal = { selections: [{ recipe_id: '10', reason: '登録魚ごはんと本人向けの登録豆ごはんです。',
      alternatives: [{ recipe_id: '11' }],
      ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) }] };
    const text = JSON.stringify(proposal);
    let delivered;
    const model = modelWithResponses([searchResponse, call => {
      delivered = call.prompt.find(message => message.role === 'system').content;
      return textResponse(text);
    }, textResponse(text)]);
    const result = await generateProposal({ input,
      schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
      model, search: async () => rawSearch, maxSteps: 3, maxOutputTokens: 1024 });
    assert.ok(delivered.includes('出力にmember_refsや対象者・人数を追加しないでください。'));
    assert.ok(delivered.includes('対象者は原回答の一致検証後、Pythonが家庭の苦手タグ・登録代替関係から確定します。'));
    assert.ok(delivered.includes('出力前に主料理・代替IDと苦手タグ・代替関係の一致を確認してください。'));
    // The same exact tag/relation rule also gates Backend search/adoption.
    assert.ok(delivered.includes('主料理のalternative_relations.dislike_tag_codeが対象者の苦手タグと一致する場合にのみ'));
    assert.deepEqual(result.formatted, proposal);
    assert.equal(result.validation.contentPreservation, 'passed');
    assert.equal(result.domainValidation, 'pending');
  }
});

test('a hidden but retrieved alternative remains intact for the Backend safety check', async () => {
  for (const kind of ['today', 'three_days']) {
    const input = { kind, mode: 'no_cooking_water', cooking_time_minutes: 30, stocks: [], members: [
      { member_ref: 'm1', age_group: 'adult', portion: '1.0', dislikes: [] },
    ] };
    const rawSearch = { candidate_ids: ['10'], recipes: [
      { id: '10', tags: [{ code: 'milk' }] }, { id: '11', tags: [] },
    ], alternative_relations: [{ recipe_id: '10', alternative_recipe_id: '11', dislike_tag_code: 'milk' }] };
    const proposal = { selections: [{ recipe_id: '10', reason: '登録料理',
      alternatives: [{ recipe_id: '11' }], ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) }] };
    const text = JSON.stringify(proposal);
    const model = modelWithResponses([searchResponse, call => {
      const toolResult = call.prompt.flatMap(message => Array.isArray(message.content) ? message.content : [])
        .find(value => value.type === 'tool-result').output.value;
      assert.deepEqual(toolResult.alternative_relations, []);
      assert.deepEqual(toolResult.recipes.map(recipe => recipe.id), ['10']);
      return textResponse(text);
    }, textResponse(text)]);
    const result = await generateProposal({ input,
      schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
      model, search: async () => rawSearch, maxSteps: 3, maxOutputTokens: 1024 });
    assert.equal(result.validation.idsValid, true);
    assert.equal(result.readyForDomainValidation, true);
    assert.deepEqual(result.formatted, proposal);
    assert.equal(result.stage1.text, text);
    assert.equal(result.stage2.text, text);
  }
});

test('formatter retains invalid recipient assignments and flags their deletion instead of repairing them', async () => {
  for (const kind of ['today', 'three_days']) {
    for (const ref of ['m2', 'm3']) {
      const wrong = { selections: [{ recipe_id: '10', reason: '登録料理',
        alternatives: [{ recipe_id: '11', member_refs: [ref] }],
        ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) }] };
      const raw = JSON.stringify(wrong);
      const deleted = structuredClone(wrong);
      deleted.selections[0].alternatives = [];
      for (const formatted of [raw, JSON.stringify(deleted)]) {
        let formatterSystem;
        const model = modelWithResponses([searchResponse, textResponse(raw), call => {
          formatterSystem = call.prompt.find(message => message.role === 'system').content;
          return textResponse(formatted);
        }]);
        const result = await generateProposal({
          ...options, schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
          input: { kind, mode: 'no_fire', members: [
            { member_ref: 'm1', age_group: 'adult', portion: '1.0', dislikes: [] },
            { member_ref: 'm2', age_group: 'elementary', portion: '0.8', dislikes: [] },
            { member_ref: 'm3', age_group: 'infant', portion: '0.0', dislikes: [] },
          ], stocks: [], cooking_time_minutes: 30 },
          model, search: async () => ({ candidate_ids: ['10'], recipes: [
            { id: '10', tags: [{ code: 'curry' }] }, { id: '11', tags: [] }],
            alternative_relations: [{ recipe_id: '10', alternative_recipe_id: '11', dislike_tag_code: 'curry' }] }),
        });
        assert.ok(formatterSystem.includes('不要に見える代替の削除'));
        assert.ok(formatterSystem.includes('schemaを満たすために内容を訂正しないでください。'));
        assert.equal(result.stage1.text, raw);
        assert.equal(result.stage2.text, formatted);
        assert.equal(result.domainValidation, 'pending');
        if (formatted === raw) {
          assert.deepEqual(result.formatted.selections[0].alternatives, wrong.selections[0].alternatives);
          assert.equal(result.validation.contentPreservation, 'passed');
          assert.equal(result.validation.schemaValid, false); // Old recipient fields cannot pass the new contract.
          assert.equal(result.readyForDomainValidation, false);
        } else {
          assert.equal(result.validation.contentPreservation, 'failed');
          assert.equal(result.readyForDomainValidation, false);
        }
      }
    }
  }
});

test('Stage2 must preserve a required person-specific alternative for today and three days', async () => {
  for (const kind of ['today', 'three_days']) {
    const input = { kind, mode: 'normal', cooking_time_minutes: 30, stocks: [], members: [
      { member_ref: 'm1', age_group: 'adult', portion: '1.0', dislikes: [] },
      { member_ref: 'm2', age_group: 'adult', portion: '1.0',
        dislikes: [{ kind: 'ingredient', name: '牛乳', tag_code: 'milk', group_code: null }] },
      { member_ref: 'm3', age_group: 'infant', portion: '0.0', dislikes: [] },
    ] };
    const source = { selections: [{ recipe_id: '21', reason: '登録牛乳料理。苦手な本人に登録豆乳料理を出します。',
      alternatives: [{ recipe_id: '22' }],
      ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) }] };
    const original = JSON.stringify(source);
    for (const change of ['unchanged', 'delete-alternative', 'change-id']) {
      const formatted = structuredClone(source);
      if (change === 'delete-alternative') formatted.selections[0].alternatives = [];
      if (change === 'change-id') formatted.selections[0].alternatives[0].recipe_id = '21';
      const second = JSON.stringify(formatted);
      const model = modelWithResponses([searchResponse, textResponse(original), textResponse(second)]);
      const result = await generateProposal({ input,
        schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds: selectProposalIds,
        search: async () => ({ candidate_ids: ['21'], recipes: [
          { id: '21', name: '登録牛乳料理', tags: [{ code: 'milk' }] },
          { id: '22', name: '登録豆乳料理', tags: [{ code: 'soy_milk' }] },
        ], alternative_relations: [{ recipe_id: '21', alternative_recipe_id: '22', dislike_tag_code: 'milk' }] }),
        model, maxSteps: 3, maxOutputTokens: 1024 });
      assert.equal(result.stage1.text, original, change);
      assert.equal(result.stage2.text, second, change);
      assert.deepEqual(result.formatted, formatted, change); // Never quietly repair the formatter output.
      assert.equal(result.validation.schemaValid, true, change);
      assert.equal(result.validation.idsValid, true, change);
      assert.equal(result.validation.contentPreservation, change === 'unchanged' ? 'passed' : 'failed', change);
      assert.equal(result.readyForDomainValidation, change === 'unchanged', change);
      assert.equal(result.domainValidation, 'pending'); // Backend still decides eligibility.
      assert.deepEqual(source.selections[0].alternatives, [{ recipe_id: '22' }]);
    }
  }
});
