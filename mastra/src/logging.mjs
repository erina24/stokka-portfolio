// Only fixed startup events. Existing Agent/HTTP WARN and ERROR diagnostics
// remain unchanged; SDK payload logging must stay disabled in both modes.
export function resolveLogEnvironment(value) {
  if (value === undefined || value === '') return { environment: 'production', invalid: false };
  if (value === 'development' || value === 'production') return { environment: value, invalid: false };
  return { environment: 'production', invalid: true };
}

export function logStartup(env = process.env, sink = console) {
  const { environment, invalid } = resolveLogEnvironment(env.LOG_ENV);
  const emit = (level, event) => {
    try { sink[level.toLowerCase()](JSON.stringify({ event, level, service: 'mastra', environment })); }
    catch { /* No raw-error fallback: diagnostics must not stop HTTP service. */ }
  };
  if (invalid) emit('WARN', 'log_environment_invalid');
  if (environment === 'development') emit('DEBUG', 'meal_logging_configured');
  emit('INFO', 'meal_http_listening');
}
