import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { $RefParser } from '@hey-api/json-schema-ref-parser';

test('OpenAPI parser resolves external YAML pointers without coercing quoted scalars', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'portal-schema-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const entry = join(dir, 'api.yaml');
  await writeFile(entry, "openapi: 3.1.0\ncomponents:\n  schemas:\n    Code:\n      $ref: './types.yaml#/Code'\n");
  await writeFile(join(dir, 'types.yaml'), "Code:\n  type: string\n  examples: ['001', 'false']\n");
  const api = await new $RefParser().bundle({ pathOrUrlOrSchema: entry });
  const ref = api.components.schemas.Code.$ref;
  assert.match(ref, /^#\/components\/schemas\//);
  assert.deepEqual(api.components.schemas[ref.split("/").at(-1)], { type: 'string', examples: ['001', 'false'] });
  await writeFile(join(dir, 'types.yaml'), 'Code: [invalid\n');
  await assert.rejects(new $RefParser().bundle({ pathOrUrlOrSchema: entry }), /parse|YAML/i);
});
