import { isDeepStrictEqual } from 'node:util';
import { z } from 'zod';

// Same membership boundary as Python recipe_id_validation.py; never coerce IDs.
export const recipeId = z.string().regex(/^[0-9]+$/);
const selectedIds = z.object({ mainIds: z.array(recipeId), alternativeIds: z.array(recipeId) }).strict();
const searchResult = z.object({ candidate_ids: z.array(recipeId), recipes: z.array(z.object({ id: recipeId }).passthrough()) }).passthrough();

export class AgentBoundaryError extends Error {
  constructor(code, statusCode) {
    super(code);
    this.name = 'AgentBoundaryError';
    this.code = code;
    if (statusCode !== undefined) this.statusCode = statusCode;
  }
}

export function cloneJson(value) {
  // Fail on undefined, functions, nonfinite numbers and non-JSON objects, rather
  // than silently deleting/coercing them via JSON.stringify. No secrets are logged.
  z.json().parse(value);
  return JSON.parse(JSON.stringify(value));
}

export function parseSearchResult(value) {
  try {
    const copy = cloneJson(value);
    const parsed = searchResult.parse(copy);
    if (!isDeepStrictEqual(copy, parsed)) throw new Error();
    const ids = new Set(parsed.recipes.map(recipe => recipe.id));
    if (parsed.candidate_ids.some(id => !ids.has(id))) throw new Error();
    return parsed;
  } catch {
    throw new AgentBoundaryError('SEARCH_RESPONSE_INVALID');
  }
}

export function parseJsonText(text) {
  const value = JSON.parse(text);
  // JSON.parse otherwise silently keeps only the last occurrence of a key.
  // Syntax has already been checked, so only strings and container punctuation
  // need scanning here; escaped spellings of the same key are compared decoded.
  const stack = [];
  for (const [token] of text.matchAll(/"(?:[^"\\]|\\.)*"|[{}\[\],]/g)) {
    if (token === '{') stack.push({ keys: new Set(), expectsKey: true });
    else if (token === '[') stack.push(null);
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)) stack.at(-1).expectsKey = true;
    else if (token.startsWith('"') && stack.at(-1)?.expectsKey) {
      const frame = stack.at(-1), key = JSON.parse(token);
      if (frame.keys.has(key)) throw new Error('Duplicate JSON key');
      frame.keys.add(key); frame.expectsKey = false;
    }
  }
  return cloneJson(value);
}

function numericPrecisionUnverified(text) {
  // Inspect source tokens: a long fraction can already round to a safe integer
  // in JSON.parse (e.g. 0.99999999999999999999 -> 1). Strings stay untouched.
  for (const [token] of jsonBody(text).matchAll(/"(?:[^"\\]|\\.)*"|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/g)) {
    if (!token.startsWith('"') && (!/^-?[0-9]+$/.test(token) || !Number.isSafeInteger(Number(token)))) return true;
  }
  return false;
}

function jsonBody(text) {
  if (typeof text !== 'string') throw new Error();
  // Only a whole-document JSON fence is unwrapped; no substring extraction/repair.
  // ASCII JSON whitespace only, identical to Backend _proposal_json().
  const trimmed = text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, '');
  const fence = trimmed.match(/^```(?:json)?[ \t\r\n]*\n([\s\S]*?)\n```$/);
  return fence ? fence[1] : text;
}

function readJson(text) {
  return parseJsonText(jsonBody(text));
}

export function validateProposal({ sourceText, formattedText, schema, selectIds, retrievedIds, candidateIds }) {
  const result = { jsonReadable: false, schemaValid: false, idsValid: null, mainCandidatesValid: null,
    contentPreservation: 'unverified', object: null };
  try {
    result.object = readJson(formattedText);
    result.jsonReadable = true;
  } catch { return result; }
  try {
    const parsed = schema.safeParse(cloneJson(result.object));
    // A default/transform must not conceal missing or changed model output.
    result.schemaValid = parsed.success && isDeepStrictEqual(parsed.data, result.object);
  } catch { /* schema rejection remains a format failure */ }
  try {
    const source = readJson(sourceText);
    result.contentPreservation = isDeepStrictEqual(source, result.object)
      ? numericPrecisionUnverified(sourceText) || numericPrecisionUnverified(formattedText)
        ? 'unverified' : 'passed' : 'failed';
  } catch { /* prose remains unverified, even if stage2 produced valid JSON */ }
  if (result.schemaValid) {
    result.idsValid = false;
    if (candidateIds !== undefined) result.mainCandidatesValid = false;
    try {
      const retrieved = new Set(z.array(recipeId).parse(retrievedIds));
      const extractionInput = cloneJson(result.object);
      const ids = selectedIds.parse(selectIds(extractionInput));
      // Trusted adapters can still accidentally sort/rewrite in place. Never
      // let such a mutation repair a missing ID after preservation was checked.
      if (!isDeepStrictEqual(extractionInput, result.object)) throw new Error();
      result.idsValid = [...ids.mainIds, ...ids.alternativeIds].every(id => retrieved.has(id));
      if (candidateIds !== undefined) {
        const candidates = new Set(z.array(recipeId).parse(candidateIds));
        result.mainCandidatesValid = [...candidates].every(id => retrieved.has(id))
          && ids.mainIds.every(id => candidates.has(id));
      }
    } catch { /* invalid type, format or extractor output is not corrected */ }
  }
  return result;
}
