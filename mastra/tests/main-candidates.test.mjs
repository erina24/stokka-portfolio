import assert from 'node:assert/strict';
import test from 'node:test';
import { createSearchTool } from '../src/search.mjs';
import { generateProposal } from '../src/proposal.mjs';
import { proposalSchema, planProposalSchema, selectIds } from '../src/contract.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';

const requestId = '12345678-1234-4234-8234-123456789abc';
const data = () => ({ candidate_ids: ['3', '17', '78'], recipes: [
  { id: '3', name: '野菜ピラフのカレーかけ', can_be_main_meal: true },
  { id: '17', name: '子ども用甘口カレー', can_be_main_meal: true },
  { id: '78', name: 'ほうれん草のせレンジカレー', can_be_main_meal: true },
  { id: '16', name: 'わかめ飯とツナ', can_be_main_meal: true, note: null, amount: '2.40' },
], alternative_relations: [{ recipe_id: '3', alternative_recipe_id: '16', dislike_tag_code: 'curry' }] });

async function generate(kind, selections, { result = data(), second = selections, id = requestId } = {}) {
  const source = { selections }, formatted = { selections: second };
  const model = modelWithResponses([searchResponse, textResponse(JSON.stringify(source)), textResponse(JSON.stringify(formatted))]);
  const value = await generateProposal({ input: { kind, mode: 'normal', cooking_time_minutes: 10, members: [], stocks: [] },
    model, schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds,
    search: async () => result, maxSteps: 3, maxOutputTokens: 1024, requestId: id });
  return { value, model, source, formatted };
}
const pick = (kind, id = '16', alternatives = []) => ({ recipe_id: id, reason: 'PRIVATE-AI-TEXT', alternatives,
  ...(kind === 'three_days' ? { day: 1, meal: 'breakfast' } : {}) });

test('model-only eligibility differs from master capability and never mutates the raw search data', async () => {
  const raw = data(), before = structuredClone(raw), tool = createSearchTool(async () => raw);
  const projected = await tool.tool.execute({});
  assert.deepEqual(projected.recipes.map(r => [r.id, r.selectable_as_main]), [['3', true], ['17', true], ['78', true], ['16', false]]);
  assert.equal(projected.recipes.at(-1).can_be_main_meal, true);
  assert.equal(projected.recipes.at(-1).amount, '2.40');
  assert.equal(projected.recipes.at(-1).note, null);
  assert.deepEqual(raw, before);
  assert.deepEqual(tool.snapshot().candidateIds, ['3', '17', '78']);
});

test('model projection omits unrelated alternatives while retaining acquired IDs and affected alternatives', async () => {
  for (const kind of ['today', 'three_days']) {
    for (const mode of ['normal', 'no_fire', 'no_cooking_water']) {
      for (const alternativeIsMain of [false, true]) {
        const input = { kind, mode, members: [
          { age_group: 'adult', portion: '1.0', dislikes: [] },
          { age_group: 'elementary', portion: '0.8', dislikes: [{ tag_code: 'curry' }] },
          { age_group: 'infant', portion: '0.0', dislikes: [{ tag_code: 'milk' }] },
          { age_group: 'adult', portion: '0.0', dislikes: [{ tag_code: 'milk' }] },
        ] };
        const raw = { candidate_ids: alternativeIsMain ? ['1', '3', '2'] : ['1', '3'], recipes: [
          { id: '1', tags: [{ code: 'milk' }] }, { id: '2', tags: [] },
          { id: '3', tags: [{ code: 'curry' }] }, { id: '4', tags: [] },
        ], alternative_relations: [
          { recipe_id: '1', alternative_recipe_id: '2', dislike_tag_code: 'milk' },
          { recipe_id: '3', alternative_recipe_id: '4', dislike_tag_code: 'curry' },
        ] };
        const before = structuredClone({ raw, input });
        const tool = createSearchTool(async () => raw, input.members);
        const result = await tool.tool.execute({});
        assert.deepEqual(result.candidate_ids, raw.candidate_ids);
        assert.deepEqual(result.alternative_relations, [raw.alternative_relations[1]]);
        assert.deepEqual(result.recipes.map(recipe => recipe.id),
          alternativeIsMain ? ['1', '2', '3', '4'] : ['1', '3', '4']);
        assert.deepEqual(tool.snapshot().recipeIds, ['1', '2', '3', '4']);
        assert.deepEqual({ raw, input }, before);

        input.members[1].dislikes.push({ tag_code: 'milk' });
        const withMilkDislike = await createSearchTool(async () => raw, input.members).tool.execute({});
        assert.deepEqual(withMilkDislike.alternative_relations, raw.alternative_relations);
      }
    }
  }
});

test('a shared alternative stays selectable for the needed relation after an unrelated relation is omitted', async () => {
  const members = [
    { age_group: 'adult', portion: '1.0', dislikes: [] },
    { age_group: 'elementary', portion: '0.8', dislikes: [{ tag_code: 'curry' }] },
    { age_group: 'infant', portion: '0.0', dislikes: [{ tag_code: 'milk' }] },
  ];
  const unrelated = { recipe_id: '1', alternative_recipe_id: '2', dislike_tag_code: 'milk' };
  const needed = { recipe_id: '3', alternative_recipe_id: '2', dislike_tag_code: 'curry' };
  for (const relations of [[unrelated, needed], [needed, unrelated]]) {
    const raw = { candidate_ids: ['1', '3'], recipes: [
      { id: '1', tags: [{ code: 'milk' }] },
      { id: '2', tags: [], note: null, amount: '2.40' },
      { id: '3', tags: [{ code: 'curry' }] },
    ], alternative_relations: relations };
    const before = structuredClone(raw);
    const tool = createSearchTool(async () => raw, members);
    const projected = await tool.tool.execute({});
    assert.deepEqual(projected.alternative_relations, [needed]);
    assert.deepEqual(projected.recipes.map(recipe => recipe.id), ['1', '2', '3']);
    assert.deepEqual(projected.recipes.find(recipe => recipe.id === '2'),
      { ...raw.recipes[1], selectable_as_main: false });
    assert.deepEqual(projected.candidate_ids, ['1', '3']);
    assert.deepEqual(tool.snapshot().recipeIds, ['1', '2', '3']);
    assert.deepEqual(raw, before);
  }
});

test('unresolved free-text and all-infant inputs do not infer absent dislikes', async () => {
  const raw = { candidate_ids: ['1'], recipes: [
    { id: '1', tags: [{ code: 'milk' }] }, { id: '2', tags: [] },
  ], alternative_relations: [{ recipe_id: '1', alternative_recipe_id: '2', dislike_tag_code: 'milk' }] };
  for (const members of [
    [{ age_group: 'adult', portion: '1.0', dislikes: [{ tag_code: null }] }],
    [{ age_group: 'infant', portion: '0.0', dislikes: [{ tag_code: 'milk' }] }],
  ]) {
    const result = await createSearchTool(async () => raw, members).tool.execute({});
    assert.deepEqual(result.alternative_relations, raw.alternative_relations);
  }
});

test('model projection rejects missing recipe tags instead of assuming no dislikes match', async () => {
  const raw = { candidate_ids: ['1'], recipes: [{ id: '1' }, { id: '2' }],
    alternative_relations: [{ recipe_id: '1', alternative_recipe_id: '2', dislike_tag_code: 'milk' }] };
  const members = [{ age_group: 'adult', portion: '1.0', dislikes: [] }];
  const tool = createSearchTool(async () => raw, members);
  await assert.rejects(tool.tool.execute({}), { code: 'SEARCH_RESPONSE_INVALID' });
});

test('candidate membership is request-local, cumulative across Tools, and detached from snapshots', async () => {
  let count = 0;
  const tool = createSearchTool(async () => count++ ? { ...data(), candidate_ids: ['16'] } : data());
  await tool.tool.execute({});
  const second = await tool.tool.execute({});
  assert.equal(second.recipes.find(r => r.id === '16').selectable_as_main, true);
  const snapshot = tool.snapshot();
  assert.deepEqual(snapshot.candidateIds, ['3', '17', '78', '16']);
  snapshot.candidateIds.push('999');
  assert.equal(tool.snapshot().candidateIds.includes('999'), false);
  assert.deepEqual(createSearchTool(async () => data()).snapshot().candidateIds, []);
});

test('missing or inconsistent candidate IDs never fall back to every acquired recipe', async () => {
  for (const candidate_ids of [undefined, ['999'], [3]]) {
    const raw = { ...data(), candidate_ids };
    if (candidate_ids === undefined) delete raw.candidate_ids;
    const tool = createSearchTool(async () => raw);
    await assert.rejects(tool.tool.execute({}), { code: 'SEARCH_RESPONSE_INVALID' });
  }
});

for (const kind of ['today', 'three_days']) {
  test(`${kind}: captured alternative-as-main output is preserved and rejected with a fixed safe diagnostic`, async t => {
    const logs = []; t.mock.method(console, 'warn', value => logs.push(value));
    const { value, source, formatted } = await generate(kind, [pick(kind)]);
    assert.equal(value.validation.idsValid, true); // Acquired does not mean selectable as main.
    assert.equal(value.validation.mainCandidatesValid, false);
    assert.equal(value.validation.contentPreservation, 'passed');
    assert.equal(value.readyForDomainValidation, false);
    assert.equal(value.domainValidation, 'pending');
    assert.deepEqual(JSON.parse(value.stage1.text), source);
    assert.deepEqual(JSON.parse(value.stage2.text), formatted);
    assert.deepEqual(value.formatted, source);
    assert.equal(logs.length, 1);
    assert.deepEqual(JSON.parse(logs[0]), { event: 'meal_proposal_validation_failed', stage: 'proposal_validation',
      kind, internal_code: 'MAIN_CANDIDATE_MISMATCH', request_id: requestId });
    assert.equal(logs[0].includes('PRIVATE'), false);
    assert.equal(logs[0].includes('わかめ'), false);
  });
  test(`${kind}: valid main and duplicate alternatives stay intact with role-specific instructions`, async () => {
    const selections = [pick(kind, '3', [{ recipe_id: '16' }, { recipe_id: '16' }])];
    const { value, model, source } = await generate(kind, selections);
    assert.equal(value.validation.mainCandidatesValid, true);
    assert.equal(value.readyForDomainValidation, true);
    assert.deepEqual(value.formatted, source);
    const instructions = model.calls[0].prompt.find(m => m.role === 'system').content;
    assert.ok(instructions.includes('selectable_as_main'));
    assert.ok(instructions.includes('can_be_main_meal'));
    const toolResult = model.calls[1].prompt.flatMap(m => Array.isArray(m.content) ? m.content : [])
      .find(c => c.type === 'tool-result').output.value;
    assert.equal(toolResult.recipes.find(r => r.id === '16').selectable_as_main, false);
  });
  test(`${kind}: the same recipe is allowed as main when it is a candidate for this request`, async () => {
    const { value } = await generate(kind, [pick(kind)], { result: { ...data(), candidate_ids: ['16'] } });
    assert.equal(value.validation.mainCandidatesValid, true);
    assert.equal(value.readyForDomainValidation, true);
  });
  test(`${kind}: genuine empty candidates remain valid empty output`, async () => {
    const { value } = await generate(kind, [], { result: { candidate_ids: [], recipes: [], alternative_relations: [] } });
    assert.equal(value.validation.mainCandidatesValid, true);
    assert.equal(value.readyForDomainValidation, true);
  });
  test(`${kind}: a valid membership cannot conceal Stage2 correction or duplicate deletion`, async () => {
    const source = [pick(kind, '3', [{ recipe_id: '16' }, { recipe_id: '16' }])];
    const { value } = await generate(kind, source, { second: [pick(kind, '3', [{ recipe_id: '16' }])] });
    assert.equal(value.validation.mainCandidatesValid, true);
    assert.equal(value.validation.contentPreservation, 'failed');
    assert.equal(value.readyForDomainValidation, false);
  });
}

test('a diagnostic sink failure never changes invalid-output rejection', async t => {
  t.mock.method(console, 'warn', () => { throw new Error('PRIVATE-LOGGER'); });
  const { value } = await generate('today', [pick('today')]);
  assert.equal(value.validation.mainCandidatesValid, false);
  assert.equal(value.readyForDomainValidation, false);
});

test('diagnostics omit untrusted request IDs instead of printing their contents', async t => {
  const logs = []; t.mock.method(console, 'warn', value => logs.push(value));
  await generate('today', [pick('today')], { id: 'PRIVATE-REQUEST-ID' });
  assert.equal(logs.length, 1);
  assert.equal(Object.hasOwn(JSON.parse(logs[0]), 'request_id'), false);
  assert.equal(logs[0].includes('PRIVATE'), false);
});
