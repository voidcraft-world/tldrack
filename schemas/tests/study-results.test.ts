import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  STUDY_BLOCKS,
  STUDY_MISS_LIMIT,
  study_blocks,
  studyResultsSchema,
  type StudyResults,
} from '../src/study-results.ts';

/** `bench/studies/fixture.json` is the Python writer's own output (lab/tests/study_fixture.py): reading it here is the round trip. */
const FIXTURE = new URL('../../bench/studies/fixture.json', import.meta.url);
const raw = readFileSync(FIXTURE, 'utf8');
const fixture = studyResultsSchema.parse(JSON.parse(raw));
const copy = (): StudyResults => structuredClone(fixture);

/** Any object of the file, to plant a key in. */
type Loose = Record<string, unknown>;

function refused(file: unknown, path: string): void {
  const result = studyResultsSchema.safeParse(file);
  assert.equal(result.success, false, `accepted a file that is wrong at ${path}`);
  const paths = result.error!.issues.map((issue) => issue.path.join('.'));
  assert.ok(paths.some((found) => found === path || found.startsWith(`${path}.`)), `${path} is not among ${paths.join(' · ')}`);
}

/** The first block of a kind and its place. */
function block_at<K extends (typeof STUDY_BLOCKS)[number]>(file: StudyResults, kind: K) {
  const at = file.blocks.findIndex((block) => block.block === kind);
  return { at, block: study_blocks(file, kind)[0]! };
}

describe('the study fixture', () => {
  it('is read back exactly as the lab wrote it, and says that it is invented', () => {
    assert.deepEqual(fixture, JSON.parse(raw));
    assert.equal(fixture.fixture, true);
    assert.equal(fixture.commit, null);
  });

  it('has every block, on invented and on operator-graded turns, never both in one', () => {
    for (const kind of STUDY_BLOCKS) {
      const blocks = study_blocks(fixture, kind);
      assert.ok(blocks.length > 0, kind);
      const kinds = blocks.flatMap((block) => ('dataset' in block ? [block.dataset.kind] : Object.values(block.datasets).map((set) => set.kind)));
      assert.deepEqual([...new Set(kinds)].sort(), ['invented', 'operator_graded'], kind);
    }
  });

  it('has every standing, a winner that is inside the limit, and a learning curve that starts at the released voter', () => {
    const board = study_blocks(fixture, 'ensembles').find((block) => block.winner !== null)!;
    assert.ok(['inside', 'proven'].includes(board.systems.find((system) => system.name === board.winner)!.standing));
    const standings = new Set(study_blocks(fixture, 'ensembles').flatMap((block) => block.systems.map((system) => system.standing)));
    assert.deepEqual([...standings].sort(), ['inside', 'misses_only', 'over', 'proven']);
    for (const curve of study_blocks(fixture, 'learning_curve')) {
      assert.equal(curve.systems[0]!.training_rows, 0);
      assert.ok(new Set(curve.systems.map((point) => point.training_rows)).size > 2);
    }
  });
});

describe('the blind final test', () => {
  const final_at = (file: StudyResults) => file.blocks.findIndex((block) => 'dataset' in block && block.dataset.name === 'drawn');

  it('has the bound and an AUC per grade for every finalist, and no other ranked system has either', () => {
    const boards = study_blocks(fixture, 'ensembles');
    const [final, ...others] = [...boards].reverse();
    assert.equal(final!.dataset.kind, 'operator_graded');
    for (const system of final!.systems) {
      assert.ok(system.kind === undefined);
      assert.ok(system.miss_upper! >= system.misses.value!, system.name);
      assert.ok(system.auc_by_grade!.needs_you && system.auc_by_grade!.running && system.auc === null);
      assert.equal(system.standing === 'proven', system.miss_upper! <= STUDY_MISS_LIMIT, system.name);
    }
    assert.ok(others.length > 0 && others.every((block) => block.systems.every((s) => !('miss_upper' in s) && !('auc_by_grade' in s))));
  });

  it('refuses a bound that is no rate, and a grade it does not know', () => {
    const file = copy();
    const at = final_at(file);
    const system = file.blocks[at]!.systems[0] as Loose;
    system.miss_upper = 101;
    refused(file, `blocks.${at}.systems.0.miss_upper`);
    delete system.miss_upper;
    system.auc_by_grade = { needs_you: null, running: null, done: null };
    refused(file, `blocks.${at}.systems.0.auc_by_grade`);
    system.auc_by_grade = { needs_you: null, running: null };
    assert.ok(studyResultsSchema.safeParse(file).success);
  });
});

describe('the study contract', () => {
  it('refuses a planted key at every level, so no row rides in beside the numbers', () => {
    refused({ ...copy(), rows: ['a turn'] }, '');
    for (const kind of STUDY_BLOCKS) {
      const file = copy();
      const { at, block } = block_at(file, kind);
      (block as Loose).positions = [3, 7];
      refused(file, `blocks.${at}`);
      delete (block as Loose).positions;
      (block.systems[0] as Loose).row_id = '0123456789abcdef';
      refused(file, `blocks.${at}.systems.0`);
      delete (block.systems[0] as Loose).row_id;
      (block.protocol as Loose).revision = 'x';
      refused(file, `blocks.${at}.protocol`);
    }
  });

  it('refuses a row key or a text where a name belongs', () => {
    for (const planted of ['0123456789abcdef', '0123456789ab', '20260102T030405-0123456789ab', 'The import UI is not started.']) {
      for (const kind of STUDY_BLOCKS) {
        if (kind === 'questions') continue; // named by voter and question, below
        const file = copy();
        const { at, block } = block_at(file, kind);
        (block.systems[0] as Loose).name = planted;
        refused(file, `blocks.${at}.systems.0.name`);
      }
      const file = copy();
      const { at, block } = block_at(file, 'questions');
      block.systems[0]!.voter = planted;
      refused(file, `blocks.${at}.systems.0.voter`);
    }
  });

  it('refuses a block without its protocol, its turns or how its intervals were drawn', () => {
    for (const kind of STUDY_BLOCKS) {
      const sets = kind === 'gap' ? 'datasets' : 'dataset';
      for (const field of ['protocol', sets, 'interval']) {
        const file = copy();
        const { at, block } = block_at(file, kind);
        delete (block as Loose)[field];
        refused(file, `blocks.${at}.${field}`);
      }
      for (const field of ['turns', 'kind']) {
        const file = copy();
        const { at, block } = block_at(file, kind);
        const set = 'dataset' in block ? block.dataset : block.datasets.invented;
        delete (set as Loose)[field];
        refused(file, `blocks.${at}.${sets}${kind === 'gap' ? '.invented' : ''}.${field}`);
      }
      const file = copy();
      const { at, block } = block_at(file, kind);
      delete (block.protocol as Loose).id;
      refused(file, `blocks.${at}.protocol.id`);
    }
  });

  it('refuses a gap with its sides swapped', () => {
    const file = copy();
    const { at, block } = block_at(file, 'gap');
    const { invented, operator_graded } = block.datasets;
    block.datasets = { invented: operator_graded, operator_graded: invented };
    refused(file, `blocks.${at}.datasets.invented`);
  });

  it('refuses latency or memory that names no hardware, or a machine by its own name', () => {
    for (const planted of [undefined, 'my-laptop', 'studio.local', 'macos-arm64-12c+cloud']) {
      const file = copy();
      const { at, block } = block_at(file, 'resources');
      const timed = block.systems[0]!;
      if (planted === undefined) delete (timed.latency as Loose).hardware;
      else timed.latency!.hardware = planted;
      refused(file, `blocks.${at}.systems.0.latency.hardware`);
    }
    const file = copy();
    const { at, block } = block_at(file, 'resources');
    delete (block.systems[0]!.memory as Loose).hardware;
    refused(file, `blocks.${at}.systems.0.memory.hardware`);
  });

  it('refuses a standing its own counts contradict', () => {
    const file = copy();
    const at = file.blocks.findIndex((block) => block.block === 'ensembles' && block.dataset.kind === 'operator_graded');
    const block = study_blocks(file, 'ensembles').find((one) => one.dataset.kind === 'operator_graded')!;
    const over = block.systems.findIndex((system) => 100 * system.misses.count > 5 * system.misses.n);
    block.systems[over]!.standing = 'inside';
    refused(file, `blocks.${at}.systems.${over}.standing`);
    const ungraded = copy();
    const inside = study_blocks(ungraded, 'ensembles').find((one) => one.dataset.kind === 'operator_graded')!;
    const place = inside.systems.findIndex((system) => system.standing === 'inside');
    const row = inside.systems[place]!;
    assert.ok(row.kind === undefined);
    row.ungraded = 1;
    refused(ungraded, `blocks.${at}.systems.${place}.standing`);
  });

  it('refuses a share or an interval that does not add up', () => {
    const share = copy();
    const { at, block } = block_at(share, 'models');
    block.systems[0]!.checked.value = 1;
    block.systems[0]!.checked.lo = 0;
    refused(share, `blocks.${at}.systems.0.checked`);
    const interval = copy();
    block_at(interval, 'models').block.systems[0]!.auc = { value: 0.9, lo: 0.95, hi: 0.99 };
    refused(interval, `blocks.${at}.systems.0.auc`);
    const half = copy();
    block_at(half, 'models').block.systems[0]!.auc = { value: 0.9, lo: null, hi: 0.99 };
    refused(half, `blocks.${at}.systems.0.auc`);
    const more = copy();
    block_at(more, 'models').block.dataset = { ...block_at(more, 'models').block.dataset, turns: 2, open: 1, done: 1, conversations: 2 };
    refused(more, `blocks.${at}.systems.0`);
  });

  it('refuses one system twice, one block twice, and a winner nobody ranked', () => {
    const twice = copy();
    const { at, block } = block_at(twice, 'models');
    block.systems.push(structuredClone(block.systems[0]!));
    refused(twice, `blocks.${at}.systems.${block.systems.length - 1}`);
    const again = copy();
    again.blocks.push(structuredClone(again.blocks[0]!));
    refused(again, `blocks.${again.blocks.length - 1}`);
    const nobody = copy();
    const board = block_at(nobody, 'ensembles');
    board.block.winner = 'nobody';
    refused(nobody, `blocks.${board.at}.winner`);
  });
});

describe('the published comparison', () => {
  const published = new URL('../../bench/studies/2026-12-29.json', import.meta.url);
  const study = studyResultsSchema.parse(JSON.parse(readFileSync(published, 'utf8')));

  it('rejects a subset with more misses than all open turns', () => {
    const file = structuredClone(study);
    const row = study_blocks(file, 'ensembles')[0]!.systems[0]!;
    assert.ok(row.kind === 'checks');
    row.running = { count: row.misses.count + 1, n: row.misses.n };
    refused(file, 'blocks.0.systems.0');
  });

  it('rejects an inside standing when the measured miss rate exceeds the limit', () => {
    const file = structuredClone(study);
    const rows = study_blocks(file, 'ensembles')[0]!.systems;
    const at = rows.findIndex((row) => row.kind === 'checks' && row.standing === 'over');
    assert.ok(at >= 0);
    rows[at]!.standing = 'inside';
    refused(file, `blocks.0.systems.${at}.standing`);
  });

  it('requires the drop method only for operating points', () => {
    const file = structuredClone(study);
    study_blocks(file, 'gap')[0]!.interval.drops = 'mover';
    refused(file, 'blocks.1.interval.drops');
    const full = copy();
    const { at, block } = block_at(full, 'gap');
    delete block.interval.drops;
    refused(full, `blocks.${at}.interval.drops`);
  });

  it('keeps the checks separate from full rankings and the AUCs separate from operating points', () => {
    const final = study_blocks(study, 'ensembles')[0]!;
    assert.ok(final.systems.every((row) => row.kind === 'checks'));
    const gap = study_blocks(study, 'gap')[0]!;
    assert.ok(gap.systems.every((row) => row.kind === 'auc'));
    for (const key of ['vs_served', 'auc_by_grade', 'latency']) {
      const file = structuredClone(study);
      (file.blocks[0]!.systems[0] as Loose)[key] = null;
      refused(file, 'blocks.0.systems.0');
    }
    const copy = structuredClone(study);
    study_blocks(copy, 'gap')[0]!.systems[0]!.invented.turns++;
    refused(copy, 'blocks.1.systems.0');
  });
});
