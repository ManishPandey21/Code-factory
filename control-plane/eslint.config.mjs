// ESLint flat config for the console: Next.js core-web-vitals and TypeScript rules.
import { defineConfig, globalIgnores } from 'eslint/config';
import nextVitals from 'eslint-config-next/core-web-vitals';
import nextTs from 'eslint-config-next/typescript';

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // The React Compiler rules flag the console's established pattern (effects that reset
    // selection or derive state from polled data). Rewriting those effects needs UI tests
    // first, so they warn instead of failing the build; every other rule stays an error.
    rules: {
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/purity': 'warn',
      'react-hooks/static-components': 'warn',
      'react-hooks/preserve-manual-memoization': 'warn',
    },
  },
  globalIgnores(['.next/**', 'node_modules/**', 'out/**', 'next-env.d.ts']),
]);
