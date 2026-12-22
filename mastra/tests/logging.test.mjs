import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:net';
import test from 'node:test';
import { logStartup, resolveLogEnvironment } from '../src/logging.mjs';

const privateValue = 'SYNTHETIC_PRIVATE_TOKEN_AND_FAMILY';

test('LOG_ENV selects DEBUG only for development and defaults safely to INFO', () => {
  for (const [value, environment, invalid] of [
    [undefined, 'production', false], ['', 'production', false],
    ['development', 'development', false], ['production', 'production', false],
    [privateValue, 'production', true], [17, 'production', true],
  ]) {
    assert.deepEqual(resolveLogEnvironment(value), { environment, invalid });
    const rows = [];
    const sink = Object.fromEntries(['debug', 'info', 'warn'].map(level => [level, text => rows.push([level, JSON.parse(text)])]));
    logStartup({ LOG_ENV: value, OPENROUTER_API_KEY: privateValue }, sink);
    assert.equal(rows.some(([level]) => level === 'debug'), environment === 'development');
    assert.equal(rows.some(([level]) => level === 'info'), true);
    assert.equal(rows.some(([level]) => level === 'warn'), invalid);
    assert.equal(JSON.stringify(rows).includes(privateValue), false);
  }
});

test('startup diagnostics tolerate output failures without logging raw errors', () => {
  const sink = Object.fromEntries(['debug', 'info', 'warn'].map(level => [level, () => { throw new Error(privateValue); }]));
  assert.doesNotThrow(() => logStartup({ LOG_ENV: 'development' }, sink));
  assert.doesNotThrow(() => logStartup({ LOG_ENV: privateValue }, sink));
});

test('actual HTTP startup uses LOG_ENV while live/ready and internal auth stay unchanged', async () => {
  for (const environment of ['development', 'production', privateValue]) {
    const listener = createServer(); listener.listen(0, '127.0.0.1'); await once(listener, 'listening');
    const port = listener.address().port; await new Promise(resolve => listener.close(resolve));
    const child = spawn(process.execPath, ['src/start.mjs'], {
      cwd: new URL('..', import.meta.url),
      env: { ...process.env, PORT: String(port), LOG_ENV: environment, BACKEND_RECIPE_SEARCH_URL: 'http://127.0.0.1:1/search',
        OPENROUTER_API_KEY: privateValue, MASTRA_INTERNAL_TOKEN: privateValue,
        MEAL_AGENT_MODEL: 'openrouter/example/test-model' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    const chunks = [];
    child.stdout.on('data', chunk => chunks.push(chunk.toString()));
    child.stderr.on('data', chunk => chunks.push(chunk.toString()));
    const exited = once(child, 'exit');
    try {
      let ready = false;
      for (let index = 0; index < 750; index++) {
        try {
          const response = await fetch(`http://127.0.0.1:${port}/health/live`);
          if (response.status === 200) { ready = true; break; }
        } catch { /* child startup */ }
        await new Promise(resolve => setTimeout(resolve, 20));
      }
      assert.equal(ready, true);
      assert.equal((await fetch(`http://127.0.0.1:${port}/health/ready`)).status, 200);
      const denied = await fetch(`http://127.0.0.1:${port}/internal/v1/meal-proposals`, { method: 'POST',
        headers: { authorization: 'Bearer wrong', 'content-type': 'application/json' }, body: '{}' });
      assert.equal(denied.status, 401);
    } finally { child.kill('SIGTERM'); await exited; }
    const output = chunks.join('');
    assert.equal(output.includes(privateValue), false);
    const rows = output.trim().split('\n').map(line => JSON.parse(line));
    assert.equal(rows.some(row => row.event === 'meal_logging_configured' && row.level === 'DEBUG'), environment === 'development');
    assert.equal(rows.some(row => row.event === 'meal_http_listening' && row.level === 'INFO'), true);
    assert.equal(rows.some(row => row.event === 'log_environment_invalid' && row.level === 'WARN'), environment === privateValue);
  }
});
