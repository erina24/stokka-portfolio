import assert from 'node:assert/strict';
import test from 'node:test';
import { proposalSchema, planProposalSchema } from '../src/contract.mjs';
import { validateProposal } from '../src/validation.mjs';
import { selectIds } from '../src/contract.mjs';

const choice = { recipe_id: '1', reason: '登録料理', alternatives: [{ recipe_id: '2' }, { recipe_id: '2' }] };
for (const [kind, schema, selection] of [['today', proposalSchema, choice],
  ['three_days', planProposalSchema, { ...choice, day: 1, meal: 'dinner' }]]) {
  test(`${kind}: ID-only duplicate choices are preserved until Python assignment`, () => {
    const source = { selections: [selection] };
    const text = JSON.stringify(source);
    assert.deepEqual(schema.parse(source), source);
    const result = validateProposal({ sourceText: text, formattedText: text, schema, selectIds,
      retrievedIds: ['1', '2'] });
    assert.equal(result.contentPreservation, 'passed');
    assert.equal(result.idsValid, true);
    assert.deepEqual(result.object, source);
  });
  test(`${kind}: formatter must not drop duplicate choices or add recipients`, () => {
    const source = { selections: [selection] };
    for (const alternatives of [[{ recipe_id: '2' }], [{ recipe_id: '2', member_refs: ['m1'] }]]) {
      const changed = { selections: [{ ...selection, alternatives }] };
      const result = validateProposal({ sourceText: JSON.stringify(source), formattedText: JSON.stringify(changed),
        schema, selectIds, retrievedIds: ['1', '2'] });
      assert.notEqual(result.contentPreservation, 'passed');
    }
    assert.equal(schema.safeParse({ selections: [{ ...selection,
      alternatives: [{ recipe_id: '2', member_refs: ['m1'] }] }] }).success, false);
  });
}
