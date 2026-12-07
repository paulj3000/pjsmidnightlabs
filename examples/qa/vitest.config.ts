// Vitest: add the JUnit reporter next to the default one, then send the file:
//   npx vitest run
//   examples/qa/send-junit.sh reports/vitest-junit.xml frontend-unit vitest
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    reporters: ['default', 'junit'],
    outputFile: { junit: 'reports/vitest-junit.xml' },
  },
});
