import { createServer } from 'node:http';
import { createHash, timingSafeEqual } from 'node:crypto';
import { generateProposal, DEFAULT_MODEL } from './proposal.mjs';
import { createSearchClient } from './search.mjs';
import { AgentBoundaryError, parseJsonText } from './validation.mjs';
import { inputSchema, proposalSchema, planProposalSchema, selectIds, decodeSearchResponse } from './contract.mjs';

function endpoint(value) {
  if (typeof value !== 'string' || /[\x00-\x20\x7f]/.test(value)) throw new Error();
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash
      || url.port === '0') throw new Error();
  return value;
}
function nonblank(value) {
  if (typeof value !== 'string' || !value.trim() || /[\x00-\x1f\x7f]/.test(value)) throw new Error();
  return value;
}
export function readConfig(env) {
  try {
    const port = Number(env.PORT ?? '4111'), timeoutSeconds = Number(env.MEAL_AGENT_TIMEOUT_SECONDS ?? '220');
    if (!Number.isInteger(port) || port < 1 || port > 65535
        || !Number.isInteger(timeoutSeconds) || timeoutSeconds < 1 || timeoutSeconds > 220) throw new Error();
    const model = env.MEAL_AGENT_MODEL ?? DEFAULT_MODEL;
    if (!/^openrouter\/[A-Za-z0-9_.:/-]+$/.test(model)) throw new Error();
    return { port, timeoutMs: timeoutSeconds * 1000, model,
      searchUrl: endpoint(env.BACKEND_RECIPE_SEARCH_URL), token: nonblank(env.MASTRA_INTERNAL_TOKEN),
      apiKey: nonblank(env.OPENROUTER_API_KEY) };
  } catch { throw new AgentBoundaryError('INVALID_CONFIGURATION'); }
}

function equalSecret(actual, expected) {
  if (typeof actual !== 'string') return false;
  const digest = value => createHash('sha256').update(value).digest();
  return timingSafeEqual(digest(actual), digest(expected));
}
function failureStage(code) {
  // These codes have a single known origin. Generic/config/cancellation errors
  // can arise at multiple boundaries and must not be guessed from their text.
  switch (code) {
    case 'INVALID_SEARCH_REQUEST':
    case 'SEARCH_CANCELLED':
    case 'SEARCH_TIMEOUT':
    case 'SEARCH_UNAVAILABLE':
    case 'SEARCH_HTTP_ERROR':
    case 'SEARCH_RESPONSE_INVALID':
      return 'recipe_search';
    case 'PROPOSAL_MODEL_ERROR':
    case 'PROPOSAL_TEXT_MISSING':
    case 'TOOL_NOT_EXECUTED':
      return 'proposal';
    case 'FORMATTER_MODEL_ERROR':
      return 'formatter';
    default:
      return 'unknown';
  }
}

// This only extracts an ID for log correlation; it does not verify the signed context.
function requestIdFromContext(value) {
  try {
    if (typeof value !== 'string') return null;
    const parts = value.split('.');
    if (parts.length !== 3) return null;
    const encoded = parts[1];
    const json = Buffer.from(encoded + '='.repeat((4 - encoded.length % 4) % 4), 'base64url').toString('utf8');
    const data = JSON.parse(json);
    return typeof data.request_id === 'string'
      && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(data.request_id)
      ? data.request_id : null;
  } catch {
    return null;
  }
}
function json(res, status, body, beforeSend) {
  if (res.destroyed || res.writableEnded) return;
  const encoded = JSON.stringify(body);
  beforeSend?.();
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(encoded);
}
function aborted(signal, work) {
  return new Promise((resolve, reject) => {
    const cancel = () => reject(new AgentBoundaryError('GENERATION_CANCELLED'));
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
    Promise.resolve().then(work).then(resolve, reject)
      .finally(() => signal.removeEventListener('abort', cancel));
  });
}

export function createMealServer({ env = process.env, generate = generateProposal, model, timeoutMs } = {}) {
  let config;
  try { config = readConfig(env); } catch { /* live still works, ready fails closed */ }
  const controllers = new Set();
  const server = createServer(async (req, res) => {
    if (req.method === 'GET' && req.url === '/health/live') return json(res, 200, { status: 'ok' });
    if (req.method === 'GET' && req.url === '/health/ready') {
      return json(res, config ? 200 : 503, { status: config ? 'ready' : 'not_ready' });
    }
    if (req.method !== 'POST' || req.url !== '/internal/v1/meal-proposals') {
      return json(res, 404, { error: { code: 'NOT_FOUND' } });
    }
    if (!config) return json(res, 503, { error: { code: 'NOT_READY' } });
    if (!equalSecret(req.headers.authorization, 'Bearer ' + config.token)
        || typeof req.headers['x-meal-context'] !== 'string'
        || !req.headers['x-meal-context'] || req.headers['x-meal-context'].length > 4096
        || req.headers['content-type']?.split(';')[0].trim() !== 'application/json') {
      return json(res, 401, { error: { code: 'INTERNAL_UNAUTHORIZED' } });
    }
    const controller = new AbortController(); controllers.add(controller);
    let timedOut = false;
    let kind = 'unknown';
    let mode = 'unknown';
    const contextRequestId = requestIdFromContext(req.headers['x-meal-context']);
    const requestIdHeader = req.headers['x-meal-request-id'];
    const requestId = typeof requestIdHeader === 'string'
      && contextRequestId !== null
      && requestIdHeader === contextRequestId
      && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(requestIdHeader)
      ? requestIdHeader : null;
    const budget = timeoutMs ?? config.timeoutMs;
    const endsAt = performance.now() + budget;
    const checkDeadline = () => {
      if (performance.now() >= endsAt) { timedOut = true; controller.abort(); }
      if (controller.signal.aborted) throw new AgentBoundaryError('GENERATION_CANCELLED');
    };
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, budget);
    const disconnected = () => { if (!res.writableEnded) controller.abort(); };
    req.on('aborted', disconnected); res.on('close', disconnected);
    try {
      const result = await aborted(controller.signal, async () => {
        const chunks = []; let size = 0;
        const bodyTimer = setTimeout(() => controller.abort(), 10000);
        let data;
        try {
          // Keep an input validation error from implicitly destroying IncomingMessage
          // (which would otherwise race it into a misleading cancellation error).
          for await (const chunk of req.iterator({ destroyOnReturn: false })) {
            size += chunk.length;
            if (size > 1048576) throw new AgentBoundaryError('REQUEST_TOO_LARGE');
            chunks.push(chunk);
          }
          checkDeadline();
          data = inputSchema.parse(parseJsonText(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))));
          kind = data.kind;
          mode = data.mode;
          checkDeadline();
        } catch (error) {
          req.resume(); // discard any remaining bytes without retaining the body
          if (error instanceof AgentBoundaryError) throw error;
          throw new AgentBoundaryError('INVALID_INPUT');
        } finally { clearTimeout(bodyTimer); }
        const search = createSearchClient({ endpoint: config.searchUrl, timeoutMs: 10000,
          maxResponseBytes: 8388608, decodeResponse: decodeSearchResponse });
        // Credentials and routing are closed over here, never part of input,
        // schema, Tool arguments or formatter input. Signing key is Backend-only.
        return generate({ input: data, schema: data.kind === 'three_days' ? planProposalSchema : proposalSchema, selectIds,
          model: model ?? { id: config.model, apiKey: config.apiKey },
          maxSteps: 5, maxOutputTokens: 8192, signal: controller.signal,
          requestId,
          instructions: 'todayは最大3候補。three_daysは最大9食で各料理の日(day)と朝昼晩(meal)を明記し、同じ枠を重複させない。組めない枠は候補で埋めない。候補なしは明示的に空配列。reasonは100文字以内。',
          search: () => search({ payload: {}, signal: controller.signal,
            headers: { Authorization: 'Bearer ' + req.headers['x-meal-context'] } }),
        });
      });
      checkDeadline();
      json(res, 200, result, checkDeadline);
    } catch (error) {
      const code = error instanceof AgentBoundaryError ? error.code : 'GENERATION_FAILED';
      const status = timedOut ? 504 : code === 'INVALID_INPUT' ? 422 : code === 'REQUEST_TOO_LARGE' ? 413 : 502;
      if (status === 502 && code !== 'PROPOSAL_TEXT_MISSING') {
        try {
          const row = {
            event: 'meal_proposal_http_error',
            kind,
            mode,
            status_code: status,
            stage: failureStage(code),
            internal_code: code,
          };
          if (requestId) row.request_id = requestId;
          console.warn(JSON.stringify(row));
        } catch { /* Diagnostics must not replace the fixed error response. */ }
      }
      // Fixed code only. SDK/provider messages, request input and headers are never logged.
      json(res, status, { error: { code: timedOut ? 'GENERATION_TIMEOUT' : code } });
    } finally {
      clearTimeout(timer); controller.abort(); controllers.delete(controller);
      req.removeListener('aborted', disconnected); res.removeListener('close', disconnected);
    }
  });
  server.headersTimeout = 10000;
  server.requestTimeout = 240000;
  server.on('close', () => { for (const c of controllers) c.abort(); });
  server.abortRequests = () => { for (const c of controllers) c.abort(); };
  return server;
}
