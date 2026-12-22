import http from 'node:http';
import https from 'node:https';
import { constants } from 'node:buffer';
import { createTool } from '@mastra/core/tools';
import { z } from 'zod';
import { AgentBoundaryError, cloneJson, parseJsonText, parseSearchResult } from './validation.mjs';

export function createSearchClient({ endpoint, timeoutMs, maxResponseBytes, decodeResponse }) {
  let url;
  try {
    if (typeof endpoint !== 'string' || /[\x00-\x20\x7f]/.test(endpoint)) throw new Error();
    url = new URL(endpoint);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash
        || url.port === '0' || !Number.isSafeInteger(timeoutMs) || timeoutMs <= 0 || timeoutMs > 2147483647
        || !Number.isSafeInteger(maxResponseBytes) || maxResponseBytes <= 0
        || maxResponseBytes >= constants.MAX_LENGTH || typeof decodeResponse !== 'function') throw new Error();
  } catch { throw new AgentBoundaryError('INVALID_CONFIGURATION'); }

  return async function search({ payload, headers = {}, signal } = {}) {
    let body, requestHeaders;
    try {
      body = Buffer.from(JSON.stringify(cloneJson(payload)));
      if (!headers || typeof headers !== 'object' || Array.isArray(headers)) throw new Error();
      requestHeaders = { 'Content-Type': 'application/json', Accept: 'application/json', 'Content-Length': body.length };
      const seen = new Set();
      for (const [key, value] of Object.entries(headers)) {
        http.validateHeaderName(key);
        if (typeof value !== 'string' || /[\x00-\x1f\x7f]/.test(value)) throw new Error();
        http.validateHeaderValue(key, value);
        const lower = key.toLowerCase();
        if (seen.has(lower) || ['host', 'content-length', 'content-type', 'accept',
          'connection', 'transfer-encoding'].includes(lower)) throw new Error();
        seen.add(lower); requestHeaders[key] = value;
      }
    } catch { throw new AgentBoundaryError('INVALID_SEARCH_REQUEST'); }
    if (signal?.aborted) throw new AgentBoundaryError('SEARCH_CANCELLED');

    return new Promise((resolve, reject) => {
      let timer, done = false, timedOut = false;
      const finish = (error, value) => {
        if (done) return;
        done = true; clearTimeout(timer);
        if (error) reject(error); else resolve(value);
      };
      const failed = () => new AgentBoundaryError(timedOut ? 'SEARCH_TIMEOUT'
        : signal?.aborted ? 'SEARCH_CANCELLED' : 'SEARCH_UNAVAILABLE');
      try {
        // http(s).request does not follow redirects or read environment proxies.
        // Endpoint is trusted constructor config, never a model/public-body field.
        const request = (url.protocol === 'https:' ? https : http).request(url, {
          method: 'POST', headers: requestHeaders, signal,
        }, response => {
          if (response.statusCode < 200 || response.statusCode >= 300) {
            finish(new AgentBoundaryError('SEARCH_HTTP_ERROR', response.statusCode));
            response.destroy(); return;
          }
          const type = response.headers['content-type']?.split(';')[0].trim().toLowerCase();
          const length = response.headers['content-length'];
          if (!/^application\/(?:json|[^\s/]+\+json)$/.test(type ?? '')
              || (length !== undefined && (!/^[0-9]+$/.test(length) || Number(length) > maxResponseBytes))) {
            finish(new AgentBoundaryError('SEARCH_RESPONSE_INVALID')); response.destroy(); return;
          }
          const chunks = []; let size = 0;
          response.on('data', chunk => {
            size += chunk.length;
            if (size > maxResponseBytes) {
              finish(new AgentBoundaryError('SEARCH_RESPONSE_INVALID')); response.destroy(); return;
            }
            chunks.push(chunk);
          });
          response.on('aborted', () => finish(failed()));
          response.on('error', () => finish(failed()));
          response.on('end', () => {
            if (done) return;
            try {
              const text = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks));
              // Adapter is trusted server code (production: contract.mjs).
              // No experiment fixture fallback or model-selected schema.
              finish(null, parseSearchResult(decodeResponse(parseJsonText(text))));
            } catch { finish(new AgentBoundaryError('SEARCH_RESPONSE_INVALID')); }
          });
        });
        request.on('error', () => finish(failed()));
        timer = setTimeout(() => { timedOut = true; request.destroy(); finish(failed()); }, timeoutMs);
        timer.unref();
        request.end(body);
      } catch { finish(new AgentBoundaryError('INVALID_SEARCH_REQUEST')); }
    });
  };
}

function modelSearchResult(result, members) {
  if (members === undefined) return result;
  if (!Array.isArray(members)) throw new AgentBoundaryError('INVALID_SEARCH_REQUEST');
  for (const member of members) {
    if (!member || typeof member !== 'object' || typeof member.age_group !== 'string'
        || typeof member.portion !== 'string'
        || !Number.isFinite(Number(member.portion)) || !Array.isArray(member.dislikes)
        || member.dislikes.some(dislike => !dislike || typeof dislike !== 'object'
          || (dislike.tag_code !== null && typeof dislike.tag_code !== 'string'))) {
      throw new AgentBoundaryError('INVALID_SEARCH_REQUEST');
    }
  }
  const normal = members.filter(member => member.age_group !== 'infant' && Number(member.portion) > 0);
  if (!normal.length || normal.some(member => member.dislikes.some(dislike => dislike.tag_code === null))) return result;
  if (!Array.isArray(result.alternative_relations)) throw new AgentBoundaryError('SEARCH_RESPONSE_INVALID');
  const recipes = new Map(result.recipes.map(recipe => [recipe.id, recipe]));
  const disliked = new Set(normal.flatMap(member => member.dislikes.map(dislike => dislike.tag_code)));
  const relations = result.alternative_relations.filter(relation => {
    const main = recipes.get(relation.recipe_id);
    if (!main || !Array.isArray(main.tags)
        || main.tags.some(tag => !tag || typeof tag.code !== 'string')) throw new AgentBoundaryError('SEARCH_RESPONSE_INVALID');
    return main.tags.some(tag => disliked.has(tag.code));
  });
  const retained = new Set([...result.candidate_ids, ...relations.map(relation => relation.alternative_recipe_id)]);
  return { ...result, recipes: result.recipes.filter(recipe => retained.has(recipe.id)), alternative_relations: relations };
}

export function createSearchTool(search, members) {
  if (typeof search !== 'function') throw new AgentBoundaryError('INVALID_CONFIGURATION');
  // A new ledger/Tool is created for each proposal request; no module-wide cache.
  const state = { calls: 0, completedCalls: 0, recipeIds: new Set(), candidateIds: new Set(), error: null };
  const tool = createTool({
    id: 'searchRecipes', description: '登録済みレシピを検索する。候補は在庫材料の1つ以上一致など検索条件に合う料理であり、全材料や必要数量が在庫にあることは保証しません。各recipesのidとname・材料・手順は同じ登録料理の情報。主料理として選べるのはcandidate_ids内のIDだけです。recipesには代替料理も含み、selectable_as_mainは今回の主候補への所属を示します。can_be_main_mealはマスター属性で今回の選択許可ではありません。条件と家庭スコープはサーバーが指定済み。',
    inputSchema: z.object({}).strict(),
    execute: async () => {
      state.calls++;
      try {
        const result = parseSearchResult(await search());
        for (const recipe of result.recipes) state.recipeIds.add(recipe.id);
        for (const id of result.candidate_ids) state.candidateIds.add(id);
        const projected = modelSearchResult(result, members);
        const candidates = new Set(projected.candidate_ids);
        state.completedCalls++;
        // Seed-maintenance codes (R005 etc.) are not selectable DB IDs. Keep
        // them in the Backend data, but expose only the DB identity to the model.
        return { ...projected, recipes: projected.recipes.map(recipe => {
          const modelRecipe = { ...recipe };
          delete modelRecipe.code;
          modelRecipe.selectable_as_main = candidates.has(recipe.id);
          return modelRecipe;
        }) };
      } catch (error) {
        state.error ??= error instanceof AgentBoundaryError ? error.code : 'SEARCH_UNAVAILABLE';
        throw new AgentBoundaryError(state.error);
      }
    },
  });
  return { tool, snapshot: () => ({ calls: state.calls, completedCalls: state.completedCalls,
    recipeIds: [...state.recipeIds], candidateIds: [...state.candidateIds], error: state.error }) };
}
