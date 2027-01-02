import { Agent, type ClientRequestArgs } from 'node:http';
import { createConnection, type NetConnectOpts, type Socket } from 'node:net';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react-swc';

const apiTarget = process.env.ACCOUNTING_API_PROXY || 'http://127.0.0.1:8000';
// Vite otherwise closes the upstream socket after every request. The isolated
// browser suite runs thousands of requests against the same local test API.
const reuseTestSockets =
  process.env.E2E_LOCAL_ISOLATION === '1' && /^http:\/\/127\.0\.0\.1:\d+$/.test(apiTarget);

class LoopbackTestAgent extends Agent {
  // Assign a socket to HTTP only after connect. On Windows an ephemeral port
  // can collide before then. Never retry a request or an established socket.
  override createConnection(
    options: ClientRequestArgs,
    ready?: (error: Error | null, socket: Socket) => void,
  ) {
    if (!ready) return super.createConnection(options);
    const dial = (first: boolean) => {
      const socket = createConnection(options as NetConnectOpts);
      const failed = (error: NodeJS.ErrnoException) => {
        socket.off('connect', connected);
        socket.destroy();
        if (
          first &&
          error.syscall === 'connect' &&
          ['EADDRINUSE', 'EADDRNOTAVAIL', 'ENOBUFS'].includes(error.code ?? '') &&
          !socket.bytesWritten
        ) {
          console.warn('[e2e] Loopback port conflict before connect, allocating another port');
          setTimeout(() => dial(false), 80);
        } else ready(error, socket);
      };
      const connected = () => {
        socket.off('error', failed);
        ready(null, socket);
      };
      socket.once('error', failed);
      socket.once('connect', connected);
    };
    dial(true);
    return undefined;
  }
}

const localServer = {
  host: '127.0.0.1',
  port: 8080,
  strictPort: true,
  proxy: {
    '/api': {
      target: apiTarget,
      changeOrigin: false,
      ...(reuseTestSockets
        ? {
            // Retire free sockets ahead of Uvicorn's five-second idle close.
            // Node's agent destroys only sockets still in its free list on timeout.
            agent: new LoopbackTestAgent({
              keepAlive: true,
              timeout: 1500,
              maxSockets: 32,
              maxFreeSockets: 8,
            }),
            headers: { connection: 'keep-alive' },
          }
        : {}),
    },
  },
};

export default defineConfig({
  // E2E cannot load file-only credentials that are absent from process.env.
  envDir: process.env.E2E_LOCAL_ISOLATION === '1' ? false : './config',
  plugins: [react()],
  // Frozen E2E candidates do not hot-reload. Test artifacts and parallel local
  // worktrees must not trigger reloads or consume watcher resources mid-case.
  server: {
    ...localServer,
    ...(process.env.E2E_LOCAL_ISOLATION === '1' ? { watch: null, hmr: false } : {}),
  },
  preview: localServer,
  build: {
    // CI measures the full static dependency closure, including shared chunks.
    manifest: true,
    target: 'es2020',
    sourcemap: false,
    // The real component harness is built only by the isolated local E2E runner.
    // Ordinary production builds must never contain synthetic identities or pages.
    ...(process.env.E2E_LOCAL_ISOLATION === '1' && process.env.E2E_DESK_SINGLE_ENTRY !== '1'
      ? {
          rollupOptions: {
            input: {
              main: 'index.html',
              n04Signing: 'e2e/fixtures/n04-package-harness.html',
              p02Close: 'e2e/fixtures/p02-close-harness.html',
              authScope: 'e2e/fixtures/auth-scope-harness.html',
            },
          },
        }
      : {}),
  },
});
