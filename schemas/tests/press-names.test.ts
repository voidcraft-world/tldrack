/**
 * A press on a card names the revision that the card was drawn from, so that the bridge can refuse one that was meant for what
 * stood there before. Read off every action that this package exports: a new one without a revision fails until it stands in
 * `NO_REVISION` with what makes that safe.
 */
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { test } from 'node:test';
import * as z from 'zod';

const NAMES_A_REVISION = /^(if_rev|if_version|if_read|rev)$/;
const MAKES_NEW = 'makes something new: it changes nothing that stood';
const ONE_JOB = 'names one job, whose work never becomes other work';
const WHOLE_QUEUE = 'is about the whole queue, not about a row of it';
const ONE_REVIEW = 'names one review, whose target never changes';
const NO_REVISION: Readonly<Record<string, string>> = {
  'fixes stop': ONE_JOB,
  'fixes start_now': ONE_JOB,
  'fixes finish': ONE_JOB,
  'fixes close_sessions': ONE_JOB,
  'fixes stop_queued': WHOLE_QUEUE,
  'fixes limit': WHOLE_QUEUE,
  'fixes finish_off': WHOLE_QUEUE,
  'reviews start': MAKES_NEW,
  'reviews cancel': ONE_REVIEW,
  'reviews rerun': ONE_REVIEW,
  'reviews retry_save': ONE_REVIEW,
  'playbooks discard': 'names one draft, and a draft never changes',
  'project-map pin': MAKES_NEW,
  'project-map propose': MAKES_NEW,
  'map-goals create_goal': MAKES_NEW,
  'map-proposals approve_text': 'sends the digest of all that the preview showed, each revision among it',
  'map-revisit dismiss_revisit': 'sends the state asked for, of one branch and key',
  'map-trial record_exposure': MAKES_NEW,
  'map-trial rate_result': 'names one record of one trial, by its start count',
  'session-tells send': MAKES_NEW,
};

/** The fields of each object that `schema` takes. */
function shapes_of(schema: z.core.$ZodType): Record<string, z.core.$ZodType>[] {
  const { def } = schema._zod;
  if (def.type === 'object') return [(def as z.core.$ZodObjectDef).shape];
  if (def.type === 'union') return (def as z.core.$ZodUnionDef).options.flatMap(shapes_of);
  if (def.type === 'pipe') return shapes_of((def as z.core.$ZodPipeDef).in);
  if (def.type === 'array') return shapes_of((def as z.core.$ZodArrayDef).element);
  return 'innerType' in def ? shapes_of(def.innerType as z.core.$ZodType) : [];
}

const names_a_revision = (shape: Record<string, z.core.$ZodType>): boolean =>
  Object.entries(shape).some(([field, inner]) => NAMES_A_REVISION.test(field) || shapes_of(inner).some(names_a_revision));

test('every press names the revision it was drawn from, or says why it needs none', async () => {
  const src = new URL('../src/', import.meta.url);
  const presses = new Map<string, boolean>();
  for (const file of readdirSync(src).filter((name) => name.endsWith('.ts'))) {
    for (const [name, schema] of Object.entries((await import(new URL(file, src).href)) as Record<string, unknown>)) {
      if (!/_(action|request)_schema$/.test(name) || !(schema instanceof z.core.$ZodType)) continue;
      for (const shape of shapes_of(schema)) {
        const verb = shape.action ?? (shape.press && shape.op);
        if (!verb) continue;
        for (const said of verb._zod.values ?? []) presses.set(`${file.slice(0, -3)} ${String(said)}`, names_a_revision(shape));
      }
    }
  }
  assert.ok(presses.size > 40, `only ${presses.size} were found`);
  const without = [...presses].filter(([, named]) => !named).map(([press]) => press);
  assert.deepEqual(without.sort(), Object.keys(NO_REVISION).sort());
});
