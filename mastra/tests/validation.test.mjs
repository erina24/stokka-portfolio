import { test } from 'node:test';
import assert from 'node:assert/strict';
import { z } from 'zod';
import { validateProposal } from '../src/validation.mjs';

export const schema = z.object({
  dishes: z.array(z.object({
    recipe_id: z.string(), reason: z.string(),
    alternatives: z.array(z.object({ recipe_id: z.string(), member_ids: z.array(z.string()) })),
  }).strict()),
}).strict();
export const proposal = { dishes: [{ recipe_id: '9007199254740993', reason: '期限が近い',
  alternatives: [{ recipe_id: '2', member_ids: ['member-test'] }] }] };
export const selectIds = value => ({ mainIds: value.dishes.map(d => d.recipe_id),
  alternativeIds: value.dishes.flatMap(d => d.alternatives.map(a => a.recipe_id)) });

function validate(overrides = {}) {
  return validateProposal({ sourceText: JSON.stringify(proposal), formattedText: JSON.stringify(proposal),
    schema, selectIds, retrievedIds: ['9007199254740993', '2'], ...overrides });
}

test('JSON, schema, IDs and exact content preservation are independent checks', () => {
  const result = validate();
  assert.equal(result.jsonReadable, true);
  assert.equal(result.schemaValid, true);
  assert.equal(result.idsValid, true);
  assert.equal(result.contentPreservation, 'passed');
  assert.deepEqual(result.object, proposal);
});

test('whole JSON fences share the Backend rule and never modify source text', () => {
  const text = JSON.stringify(proposal);
  for (const label of ['json', '']) {
    for (const secondFenced of [false, true]) {
      const sourceText = '  ```' + label + '\n' + text + '\n```  ';
      const formattedText = secondFenced ? '```json\n' + text + '\n```' : text;
      const result = validate({ sourceText, formattedText });
      assert.equal(result.schemaValid, true);
      assert.equal(result.contentPreservation, 'passed');
      assert.equal(sourceText, '  ```' + label + '\n' + text + '\n```  ');
    }
  }
  for (const sourceText of ['説明\n```json\n' + text + '\n```', '```json\n' + text,
    text + text, '```json\n' + text + '\n```\n説明', '\u0085```json\n' + text + '\n```']) {
    assert.notEqual(validate({ sourceText }).contentPreservation, 'passed');
  }
});

test('main and alternative IDs must both be retrieved; IDs are never repaired', () => {
  for (const retrievedIds of [[], ['2'], ['9007199254740993']]) {
    const result = validate({ retrievedIds });
    assert.equal(result.schemaValid, true);
    assert.equal(result.idsValid, false);
    assert.deepEqual(result.object, proposal);
  }
});

test('invalid JSON or schema is not replaced by an empty proposal', () => {
  for (const formattedText of ['', '{', '{}', 'null', '[]']) {
    const result = validate({ formattedText });
    assert.equal(result.schemaValid, false);
    assert.equal(result.idsValid, null);
    assert.notDeepEqual(result.object, { dishes: [] });
  }
});

test('free prose in stage1 does not block stage2 but preservation remains unverified', () => {
  const result = validate({ sourceText: '提案の原文。独自の材料行形式ではない。' });
  assert.equal(result.schemaValid, true);
  assert.equal(result.idsValid, true);
  assert.equal(result.contentPreservation, 'unverified');
});

test('adding, removing, changing or reordering source content fails preservation', () => {
  for (const source of [{}, { dishes: [] }, { ...proposal, missing: null },
    { dishes: [{ ...proposal.dishes[0], alternatives: [] }] }]) {
    assert.equal(validate({ sourceText: JSON.stringify(source) }).contentPreservation, 'failed');
  }
});

test('schema defaults/coercion cannot hide missing or changed data', () => {
  const defaultSchema = z.object({ dishes: z.array(z.any()).default([]) });
  const result = validate({ sourceText: '{}', formattedText: '{}', schema: defaultSchema });
  assert.equal(result.schemaValid, false);
});

test('numeric and non-ASCII IDs are rejected without coercion; repeated IDs are allowed', () => {
  for (const id of [1, '', 'R001', '１', ' 2']) {
    const result = validate({ selectIds: () => ({ mainIds: [id], alternativeIds: [] }) });
    assert.equal(result.idsValid, false);
  }
  assert.equal(validate({ selectIds: () => ({ mainIds: ['2', '2'], alternativeIds: ['2'] }) }).idsValid, true);
});

test('all-empty selections pass membership only, not domain correctness', () => {
  const text = JSON.stringify({ dishes: [] });
  const result = validate({ sourceText: text, formattedText: text, retrievedIds: [] });
  assert.equal(result.idsValid, true);
  assert.equal(result.contentPreservation, 'passed');
});

test('duplicate JSON keys must not disappear while claiming content preservation', () => {
  const text = '{"dishes":[],"dishes":' + JSON.stringify(proposal.dishes) + '}';
  assert.equal(validate({ sourceText: text }).contentPreservation, 'unverified');
  assert.equal(validate({ formattedText: text }).jsonReadable, false);
});

test('floating point or unsafe integer equality is not proof of preserved Decimal values', () => {
  for (const text of ['{"amount":0.1234567890123456789}', '{"amount":9007199254740993}',
    '{"amount":0.99999999999999999999}', '{"amount":1.00000000000000000001}']) {
    const result = validate({ sourceText: text, formattedText: text, schema: z.object({ amount: z.number() }),
      selectIds: () => ({ mainIds: [], alternativeIds: [] }) });
    assert.equal(result.contentPreservation, 'unverified');
  }
});

test('ID extraction must not mutate/repair model output after preservation was checked', () => {
  const invalid = { dishes: [{ ...proposal.dishes[0], recipe_id: '999' }] };
  const text = JSON.stringify(invalid);
  const result = validate({ sourceText: text, formattedText: text, retrievedIds: ['2'],
    selectIds: value => {
      value.dishes[0].recipe_id = '2';
      return selectIds(value);
    } });
  assert.equal(result.idsValid, false);
  assert.deepEqual(result.object, invalid);
});

test('schema preprocessing cannot overwrite the raw formatted result', () => {
  const mutatingSchema = z.preprocess(value => {
    value.dishes[0].reason = 'test-rewritten';
    return value;
  }, schema);
  const result = validate({ schema: mutatingSchema });
  assert.equal(result.schemaValid, false);
  assert.deepEqual(result.object, proposal);
});
