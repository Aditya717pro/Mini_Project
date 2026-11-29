import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.E2E_WEB_PORT ?? 5173),
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}`,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('error', (_error, _request, response) => {
            response.writeHead(503, { 'Content-Type': 'application/json' });
            response.end(
              JSON.stringify({
                detail: `Backend API is not running at http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}. Start it with "npm run dev" or "npm run dev:backend".`,
              }),
            );
          });
        },
      },
    },
  },
});
