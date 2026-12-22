// Synthetic LanguageModelV2 provider: the real Mastra Agent loop runs, but no
// OpenRouter request or paid model call is made. No fixture is production data.
export function modelWithResponses(responses) {
  const calls = [];
  function next(options) {
    calls.push(options);
    const result = responses[calls.length - 1];
    if (result instanceof Error) throw result;
    if (!result) throw new Error('test model exhausted');
    return typeof result === 'function' ? result(options) : result;
  }
  return {
    calls, specificationVersion: 'v2', provider: 'rolling-stock-test', modelId: 'test-only', supportedUrls: {},
    async doGenerate(options) {
      const result = next(options);
      return { ...result, usage: { inputTokens: 1, outputTokens: 1 }, warnings: [] };
    },
    async doStream(options) {
      const result = next(options);
      return { stream: new ReadableStream({ start(controller) {
        controller.enqueue({ type: 'stream-start', warnings: [] });
        for (const part of result.content) {
          if (part.type === 'text') {
            controller.enqueue({ type: 'text-start', id: 'test-text' });
            controller.enqueue({ type: 'text-delta', id: 'test-text', delta: part.text });
            controller.enqueue({ type: 'text-end', id: 'test-text' });
          } else controller.enqueue(part);
        }
        controller.enqueue({ type: 'finish', finishReason: result.finishReason,
          usage: { inputTokens: 1, outputTokens: 1 } });
        controller.close();
      } }) };
    },
  };
}
export const textResponse = (text, finishReason = 'stop') => ({ content: [{ type: 'text', text }], finishReason });
export const searchResponse = { content: [{ type: 'tool-call', toolCallId: 'test-search',
  toolName: 'searchRecipes', input: '{}' }], finishReason: 'tool-calls' };
