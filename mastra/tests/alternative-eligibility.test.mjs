// Contract of the instructions actually delivered to both request-local Agents.
// Synthetic provider output is not evidence of real-model selection quality.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { generateProposal } from '../src/proposal.mjs';
import { proposalSchema, planProposalSchema, selectIds } from '../src/contract.mjs';
import { modelWithResponses, searchResponse, textResponse } from './model.mjs';

test('both kinds receive exclusion and exact tag/relation/member rules without formatter repair', async () => {
  for (const kind of ['today', 'three_days']) {
    for (const choice of ['alternative', 'other_main', 'empty']) {
      const proposal = { selections: choice === 'empty' ? [] : [{
        recipe_id: choice === 'alternative' ? '1' : '3', reason: '登録料理',
        alternatives: choice === 'alternative' ? [{ recipe_id: '2' }] : [],
        ...(kind === 'three_days' ? { day: 2, meal: 'dinner' } : {}),
      }] };
      const text = JSON.stringify(proposal);
      let proposer, formatter;
      const model = modelWithResponses([searchResponse, call => {
        proposer = call.prompt.find(message => message.role === 'system').content;
        return textResponse(text);
      }, call => {
        formatter = call.prompt.find(message => message.role === 'system').content;
        return textResponse(text);
      }]);
      const result = await generateProposal({ input: { kind }, model,
        search: async () => ({ candidate_ids: ['1', '3'], recipes: [{ id: '1' }, { id: '2' }, { id: '3' }],
          alternative_relations: [{ recipe_id: '1', alternative_recipe_id: '2', dislike_tag_code: 'curry' }] }),
        schema: kind === 'today' ? proposalSchema : planProposalSchema, selectIds, maxSteps: 3, maxOutputTokens: 1024 });
      assert.ok(proposer.includes('必要な代替料理を提供できない主料理は候補から除外し、別の適切な料理を選んでください。'));
      assert.ok(proposer.includes('本人の苦手tag_code・主料理のtags[].code・alternative_relations.dislike_tag_codeの3つが一致'));
      assert.ok(proposer.includes('代替料理にも本人の苦手タグが含まれる場合は選択できません。'));
      assert.ok(proposer.includes('主料理を食べられる通常食対象者が1人も残らない場合も、その主料理は選択しないでください。'));
      assert.ok(proposer.includes('適切な候補がなければselections: []とし、3日分では成立する食事枠のみを返してください。'));
      assert.ok(formatter.includes('不要に見える代替の削除'));
      assert.ok(formatter.includes('schemaを満たすために内容を訂正しない'));
      assert.equal(result.stage1.text, text);
      assert.equal(result.stage2.text, text);
      assert.deepEqual(result.formatted, proposal);
      assert.equal(result.readyForDomainValidation, true);
    }
  }
});
