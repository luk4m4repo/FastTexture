import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Backend target for the dev server proxy. Override with:
//   FASTTEXTURE_API=http://127.0.0.1:9000 npm run dev
const apiTarget = process.env.FASTTEXTURE_API || 'http://127.0.0.1:8000';

export default defineConfig({
  // Relative base so the built dist/ can be dropped on any static host
  // (including the read-only share bundle).
  base: './',
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: apiTarget, changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1500,
  },
});
