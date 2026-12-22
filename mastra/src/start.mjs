import { createMealServer } from './server.mjs';
import { logStartup } from './logging.mjs';

const port = Number(process.env.PORT ?? '4111');
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  process.stderr.write('Invalid PORT configuration\n'); process.exitCode = 1;
} else {
  const server = createMealServer();
  server.on('error', () => { process.stderr.write('Meal HTTP service failed\n'); process.exitCode = 1; });
  server.listen(port, '0.0.0.0', () => logStartup());
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => {
    server.abortRequests(); server.close(); server.closeAllConnections();
  });
}
