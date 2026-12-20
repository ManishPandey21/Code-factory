import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

// Component tests for the console's decision flows. jsdom stands in for the browser.
export default defineConfig({
  resolve: { alias: { '@': fileURLToPath(new URL('./', import.meta.url)) } },
  test: {
    environment: 'jsdom',
    include: ['**/*.test.{ts,tsx}'],
    exclude: ['node_modules/**', '.next/**'],
  },
});
