import { existsSync, readFileSync } from 'node:fs';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** Amplify Hosting custom headers (repository root), checked as text: the file has one fixed, simple shape. */
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const CUSTOM_HTTP = path.join(ROOT, 'customHttp.yml');

type Headers = Record<string, string>;

/** Minimal reader for `customHeaders: - pattern: ... headers: - key/value` (plain or `>-` folded values). */
function readCustomHeaders(text: string): Map<string, Headers> {
  const patterns = new Map<string, Headers>();
  let current: Headers | undefined;
  let key: string | undefined;
  let folding: { indent: number; parts: string[] } | undefined;
  const finishFold = () => {
    if (folding && current && key) current[key] = folding.parts.join(' ');
    folding = undefined;
  };
  for (const raw of text.split('\n')) {
    if (folding) {
      const indent = raw.length - raw.trimStart().length;
      if (raw.trim() && indent > folding.indent) {
        folding.parts.push(raw.trim());
        continue;
      }
      finishFold();
    }
    const line = raw.replace(/\s+#.*$/, '');
    if (!line.trim() || line.trim().startsWith('#')) continue;
    let m = /^\s*- pattern: '([^']+)'\s*$/.exec(line);
    if (m) {
      current = {};
      patterns.set(m[1], current);
      continue;
    }
    m = /^\s*- key: (.+?)\s*$/.exec(line);
    if (m) {
      key = m[1];
      continue;
    }
    m = /^(\s*)value: (.*?)\s*$/.exec(line);
    if (m && current && key) {
      if (m[2] === '>-') folding = { indent: m[1].length, parts: [] };
      else current[key] = m[2];
    }
  }
  finishFold();
  return patterns;
}

describe('customHttp.yml (Amplify Hosting security and cache headers)', () => {
  expect(existsSync(CUSTOM_HTTP)).toBe(true);
  const text = readFileSync(CUSTOM_HTTP, 'utf8');
  const patterns = readCustomHeaders(text);
  const all = patterns.get('**/*') ?? {};

  it('starts with customHeaders and covers every path, hashed assets and the SPA shell', () => {
    expect(text).toMatch(/^customHeaders:$/m);
    expect([...patterns.keys()]).toEqual(['**/*', 'assets/**', 'index.html']);
  });

  it('sends HSTS without preload, nosniff, DENY framing, a strict referrer policy and a deny-all permissions policy', () => {
    expect(all['Strict-Transport-Security']).toBe('max-age=31536000; includeSubDomains');
    expect(all['Strict-Transport-Security']).not.toContain('preload');
    expect(all['X-Content-Type-Options']).toBe('nosniff');
    expect(all['X-Frame-Options']).toBe('DENY');
    expect(all['Referrer-Policy']).toBe('strict-origin-when-cross-origin');
    const permissions = all['Permissions-Policy'].split(',').map((p) => p.trim());
    for (const feature of ['camera', 'microphone', 'geolocation', 'payment', 'usb']) {
      expect(permissions).toContain(`${feature}=()`);
    }
    expect(permissions.every((p) => p.endsWith('=()'))).toBe(true);
  });

  it('ships the CSP report-only, allowing exactly the origins the app uses', () => {
    expect(all['Content-Security-Policy']).toBeUndefined();
    const csp = all['Content-Security-Policy-Report-Only'];
    const directives = new Map(
      csp
        .split(';')
        .map((d) => d.trim().split(/\s+/))
        .filter((d) => d[0])
        .map(([name, ...values]) => [name, values]),
    );
    expect(directives.get('default-src')).toEqual(["'self'"]);
    expect(directives.get('script-src')).toEqual(["'self'"]);
    expect(directives.get('object-src')).toEqual(["'none'"]);
    expect(directives.get('frame-ancestors')).toEqual(["'none'"]);
    expect(directives.get('base-uri')).toEqual(["'self'"]);
    expect(directives.get('form-action')).toEqual(["'self'"]);
    expect(directives.get('font-src')).toEqual(["'self'"]);
    expect(directives.get('img-src')).toEqual([
      "'self'",
      'data:',
      'https://gravatar.com',
      'https://www.gravatar.com',
      'https://secure.gravatar.com',
    ]);
    expect(directives.get('connect-src')).toEqual([
      "'self'",
      'https://*.execute-api.us-west-1.amazonaws.com',
      'wss://*.execute-api.us-west-1.amazonaws.com',
      'https://cognito-idp.us-west-1.amazonaws.com',
      'https://cognito-identity.us-west-1.amazonaws.com',
      'https://*.s3.amazonaws.com',
      'https://*.s3.us-west-1.amazonaws.com',
    ]);
    // Never a blanket AWS wildcard, inline/eval scripts or plain http.
    expect(csp).not.toMatch(/https:\/\/\*\.amazonaws\.com|'unsafe-eval'|http:\/\//);
    expect(directives.get('script-src')).not.toContain("'unsafe-inline'");
  });

  it('caches hashed assets for a year and always revalidates index.html', () => {
    expect(patterns.get('assets/**')).toEqual({ 'Cache-Control': 'public, max-age=31536000, immutable' });
    expect(patterns.get('index.html')).toEqual({ 'Cache-Control': 'no-cache' });
    expect(all['Cache-Control']).toBeUndefined();
  });

  it('keeps deploy/amplify-custom-headers.yml as a pointer, not a second (diverging) copy', () => {
    const legacy = readFileSync(path.join(ROOT, 'deploy', 'amplify-custom-headers.yml'), 'utf8');
    expect(legacy).toContain('customHttp.yml');
    expect(legacy.split('\n').every((l) => !l.trim() || l.trimStart().startsWith('#'))).toBe(true);
  });
});
