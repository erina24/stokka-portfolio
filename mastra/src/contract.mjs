// Internal proposal-only wire contract. Not the public API, saved meals or quantities.
import { z } from 'zod';
import { AgentBoundaryError } from './validation.mjs';

export const id = z.string().regex(/^[1-9][0-9]{0,18}$/)
  .refine(value => BigInt(value) <= 9223372036854775807n);
const memberRef = z.string().regex(/^m[1-9][0-9]*$/);
const nullableText = z.string().nullable();
export const inputSchema = z.object({
  kind: z.enum(['today', 'three_days']), mode: z.enum(['normal', 'no_fire', 'no_cooking_water']),
  cooking_time_minutes: z.number().int().nullable(),
  members: z.array(z.object({ member_ref: memberRef, age_group: z.string(), portion: z.string(),
    dislikes: z.array(z.object({ kind: z.enum(['ingredient', 'flavor']), name: z.string(),
      tag_code: nullableText, group_code: nullableText }).strict()),
  }).strict()),
  stocks: z.array(z.object({ category_minor_code: z.string(), quantity_type: z.enum(['count', 'bulk']),
    quantity: z.number().int().nullable(), remaining_level: nullableText,
    content_amount: nullableText, content_unit: nullableText, expires_on: nullableText, expiry_type: nullableText,
  }).strict()),
}).strict();

const selectionSchema = z.object({
  recipe_id: id, reason: z.string(),
  alternatives: z.array(z.object({ recipe_id: id }).strict()),
}).strict();
export const proposalSchema = z.object({ selections: z.array(selectionSchema) }).strict();
export const planProposalSchema = z.object({ selections: z.array(selectionSchema.extend({
  day: z.number().int().min(1).max(3), meal: z.enum(['breakfast', 'lunch', 'dinner']),
}).strict()).max(9) }).strict();
export const selectIds = data => ({ mainIds: data.selections.map(s => s.recipe_id),
  alternativeIds: data.selections.flatMap(s => s.alternatives.map(a => a.recipe_id)) });

export function decodeSearchResponse(value) {
  // Python DB schemas validate full recipes before serialization. Only the small
  // envelope and membership keys are consumed here; Decimal strings stay strings.
  const result = z.object({ candidate_ids: z.array(id),
    recipes: z.array(z.object({ id }).passthrough()),
    alternative_relations: z.array(z.object({ recipe_id: id, alternative_recipe_id: id,
      dislike_tag_code: nullableText }).strict()),
  }).strict().parse(value);
  const ids = new Set(result.recipes.map(r => r.id));
  if (ids.size !== result.recipes.length || result.candidate_ids.some(i => !ids.has(i))
      || result.alternative_relations.some(r => !ids.has(r.recipe_id) || !ids.has(r.alternative_recipe_id))) {
    throw new AgentBoundaryError('SEARCH_RESPONSE_INVALID');
  }
  return result;
}
