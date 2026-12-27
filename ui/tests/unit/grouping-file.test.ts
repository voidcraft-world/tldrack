/**
 * A grouping file (`grouping-file.ts`): what is read, what is refused and named, what APPLY sends, and where a stop leaves
 * it. The findings come from the schemas' own exchange, and every text in them is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { FINDING_GROUP_MAX, type FindingFix, type FindingPageReply, type FindingRecord } from '@tldrack/schemas/findings.ts';

import { parse_findings_command, type FindingsCommand, type FindingsOutcome } from '../../src/agent-rack/findings-client.ts';
import {
    GROUPING_FILE_MAX_GROUPS, applied_line, apply_groups, check_grouping, read_grouping, type CheckedGroup,
} from '../../src/findings-page/grouping-file.ts';
import { problems_in } from '../../src/findings-page/problems-view.ts';

const { steps } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];
const PULL = 'https://github.com/example/shop/pull/12';
const OTHER_PULL = 'https://github.com/example/shop/pull/13';

const id_of = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
function finding(seq: number, more: Partial<FindingRecord> = {}): FindingRecord {
    return {
        ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: null, decided_at: null,
        created_at: seq, updated_at: seq, seen_at: seq, description: `Bug ${seq}`, impact: 'It reads wrong', next_check: 'Look again', evidence: [{ text: 'Seen once' }], ...more,
    };
}
const fix = (ref: string): FindingFix => ({ ref, at: 5000, by: 'agent' });
const group = (head: number, members: number[], ref?: string): object => ({ head: id_of(head), members: members.map(id_of), ...(ref ? { fix: ref } : {}) });

function check(groups: unknown[], store: FindingRecord[]): CheckedGroup[] {
    const read = read_grouping(JSON.stringify({ groups }));
    assert.ok(read.ok, read.ok ? '' : read.error);
    return check_grouping(read.groups, problems_in([...store].sort((a, b) => b.seq - a.seq)));
}
const bad_rows = ({ rows }: CheckedGroup): string[] => rows.filter(({ bad }) => bad).map(({ id, says }) => `${id} ${says}`);
const standings = (groups: CheckedGroup[]): string[] => groups.map(({ standing }) => standing);

/** A bridge that keeps findings as the real one does, and stops at link `stop_at` in the way it is told to. */
function bridge(store: FindingRecord[], stop_at = Infinity, how: 'refused' | 'unknown' | 'hidden' = 'refused') {
    const sent: string[] = [];
    let links = 0;
    const change = (id: string, if_rev: number, more: Partial<FindingRecord>): void => {
        const held = store.find((one) => one.id === id)!;
        assert.equal(held.rev, if_rev, `${id} is linked at the rev that was read`);
        Object.assign(held, { rev: held.rev + 1, ...more });
    };
    async function send(command: FindingsCommand): Promise<FindingsOutcome | null> {
        assert.deepEqual(parse_findings_command(JSON.stringify(command)), command, 'the client takes it');
        const stopped = (): boolean => ++links >= stop_at;
        const failed = how === 'unknown' ? ({ status: 'unknown', error: 'no answer' } as const) : ({ status: 'refused', error: 'the store is full' } as const);
        if (command.do === 'group') {
            const of = command.findings.length;
            for (const [done, { id, if_rev }] of command.findings.entries()) {
                const head = { action: 'link', target: id, rev: if_rev } as const;
                if (stopped()) {
                    if (how === 'hidden') return done ? { ...head, status: 'done', id, state: 'open', batch: { done, of } } : null;
                    return { ...head, ...failed, batch: { done, of } };
                }
                sent.push(`${id} under ${command.under}`);
                change(id, if_rev, { same_as: command.under });
                for (const one of store) if (one.same_as === id) one.same_as = command.under;
            }
            return { action: 'link', target: id_of(1), rev: 1, status: 'done', id: id_of(1), state: 'open', batch: { done: of, of } };
        }
        assert.ok(command.do === 'send' && command.action.action === 'link' && command.action.link.kind === 'fix');
        const { id, if_rev, link } = command.action;
        const head = { action: 'link', target: id, rev: if_rev } as const;
        if (stopped()) return how === 'hidden' ? null : { ...head, ...failed };
        sent.push(`${link.ref} on ${id}`);
        change(id, if_rev, { fix: fix(link.ref) });
        return { ...head, status: 'done', id, state: 'open' };
    }
    return { sent, send };
}

/** 40 reports of 12 bugs: the first 12 are the heads, and the other 28 are shared out among them. */
const forty = (): FindingRecord[] => Array.from({ length: 40 }, (_, i) => finding(i + 1));
const TWELVE = Array.from({ length: 12 }, (_, i) => {
    const members = Array.from({ length: 28 }, (_unused, at) => 13 + at).filter((seq) => (seq - 13) % 12 === i);
    return group(i + 1, members, i < 3 ? `https://github.com/example/shop/pull/${i + 1}` : undefined);
});

describe('a good file', () => {
    test('12 groups turn 40 rows into 12, and say so before anything is sent', async () => {
        const store = forty();
        const groups = check(TWELVE, store);
        assert.deepEqual(new Set(standings(groups)), new Set(['ready']));
        assert.equal(groups.reduce((sum, { joins }) => sum + joins, 0), 40);
        assert.deepEqual(groups[0]!.rows.map(({ finding: one, says }) => `${one?.description} ${says}`), ['Bug 1 is the main report', 'Bug 13 will join', 'Bug 25 will join', 'Bug 37 will join']);
        assert.deepEqual(groups[0]!.fix, { ref: 'https://github.com/example/shop/pull/1', says: 'will be linked' });

        const { sent, send } = bridge(store);
        const seen: number[] = [];
        const applied = await apply_groups(groups, send, (number) => seen.push(number));
        assert.equal(applied_line(applied), 'Applied 12 of 12 groups.');
        assert.deepEqual(seen, applied.done);
        assert.equal(sent.length, 28 + 3);
        assert.equal(problems_in(store).length, 12);
        assert.deepEqual(new Set(problems_in(store).map(({ id }) => id)), new Set(Array.from({ length: 12 }, (_, i) => id_of(i + 1))));

        const again = check(TWELVE, store);
        assert.deepEqual(new Set(standings(again)), new Set(['applied']));
        assert.ok(again.every(({ commands }) => commands.length === 0));
        assert.deepEqual((await apply_groups(again, send)).done, []);
        assert.equal(sent.length, 31, 'applying again sends nothing');
    });

    test('a problem joins with what is under it when the file names all of it', async () => {
        const store = [finding(1), finding(2, { rev: 4 }), finding(3, { same_as: id_of(2) })];
        const [one] = check([group(1, [3, 2])], store) as [CheckedGroup];
        assert.equal(one.joins, 2);
        assert.deepEqual(one.commands, [{ do: 'group', under: id_of(1), findings: [{ id: id_of(2), if_rev: 4 }] }]);
        await apply_groups([one], bridge(store).send);
        assert.deepEqual(standings(check([group(1, [3, 2])], store)), ['applied']);
    });

    test('a group may add to a problem that has other reports', () => {
        const [one] = check([group(1, [3])], [finding(1), finding(2, { same_as: id_of(1) }), finding(3)]) as [CheckedGroup];
        assert.equal(one.standing, 'ready');
    });
});

describe('the fix', () => {
    const says = (store: FindingRecord[]): [string, string | undefined, number] => {
        const [one] = check([group(1, [2], PULL)], store) as [CheckedGroup];
        return [one.standing, one.fix?.says, one.commands.length];
    };
    test('is linked once, whoever linked it, and never over another one', () => {
        const under = { same_as: id_of(1) };
        assert.deepEqual(says([finding(1), finding(2, under)]), ['ready', 'will be linked', 1]);
        assert.deepEqual(says([finding(1, { fix: fix(PULL) }), finding(2, under)]), ['applied', 'is linked', 0]);
        assert.deepEqual(says([finding(1), finding(2, { ...under, fix: fix(PULL) })]), ['applied', 'is linked', 0]);
        // An agent claimed a later one after the file was applied: applying again must not put the old one back on top.
        assert.deepEqual(says([finding(1, { fix: fix(OTHER_PULL) }), finding(2, under)]), ['applied', 'is not linked: the main report has another fix, example/shop#13', 0]);
    });
});

describe('a group that is refused', () => {
    test('names each unknown id, and nothing of that group is sent', async () => {
        const store = [finding(1), finding(2), finding(3), finding(4)];
        const groups = check([group(1, [2, 90, 91]), group(3, [4])], store);
        assert.deepEqual(standings(groups), ['refused', 'ready']);
        assert.deepEqual(bad_rows(groups[0]!), [`${id_of(90)} is unknown: no finding has this id`, `${id_of(91)} is unknown: no finding has this id`]);
        assert.deepEqual(groups[0]!.commands, []);
        const { sent, send } = bridge(store);
        assert.deepEqual((await apply_groups(groups, send)).done, [2]);
        assert.deepEqual(sent, [`${id_of(4)} under ${id_of(3)}`]);
    });

    test('an id in two groups refuses both, also when one of them could not be read', () => {
        const store = [1, 2, 3, 4, 5, 6].map((seq) => finding(seq));
        const twice = check([group(1, [2]), group(3, [2, 4]), group(5, [6])], store);
        assert.deepEqual(standings(twice), ['refused', 'refused', 'ready']);
        assert.deepEqual(twice.slice(0, 2).map(bad_rows), [[`${id_of(2)} is also in group 2`], [`${id_of(2)} is also in group 1`]]);
        const unread = check([group(1, [2], 'http://example.test'), group(3, [2])], store);
        assert.deepEqual(standings(unread), ['refused', 'refused']);
        assert.deepEqual(bad_rows(unread[1]!), [`${id_of(2)} is also in group 1`]);
        assert.deepEqual(bad_rows(check([group(1, [2, 2])], store)[0]!), [`${id_of(2)} is named twice in this group`]);
        assert.deepEqual(bad_rows(check([group(1, [1, 2])], store)[0]!), [`${id_of(1)} is named twice in this group`]);
    });

    test('an id that is grouped elsewhere is named with where, as a member and as the head', () => {
        const store = [finding(1), finding(2, { same_as: id_of(9) }), finding(9)];
        assert.deepEqual(bad_rows(check([group(1, [2])], store)[0]!), [`${id_of(2)} is already grouped under ${id_of(9)}`]);
        assert.deepEqual(bad_rows(check([group(2, [1])], store)[0]!), [`${id_of(2)} is already grouped under ${id_of(9)}`]);
        assert.deepEqual(bad_rows(check([group(2, [9])], store)[0]!), [`${id_of(2)} is already grouped under ${id_of(9)}`]);
        assert.deepEqual(bad_rows(check([group(1, [9])], store)[0]!), [`${id_of(9)} already has 1 report under it that the file does not name`]);
    });

    test('one that cannot be read whole says where, and one the client would refuse says why', () => {
        const store = [finding(1), finding(2)];
        const error = (value: unknown): string => {
            const [one] = check([value], store) as [CheckedGroup];
            assert.deepEqual([one.standing, one.commands], ['refused', []]);
            return one.error ?? '';
        };
        assert.match(error(group(1, [])), /members names no finding/);
        assert.match(error({ head: id_of(1), members: [id_of(2), 'F-2'] }), /members #2 is not a finding id/);
        assert.match(error({ members: [id_of(2)] }), /head is not a finding id/);
        assert.match(error(group(1, [2], 'http://example.test')), /fix is not an https/);
        assert.match(error({ ...group(1, [2]), fixes: PULL }), /could not be read.*fixes/);
        assert.match(error(null), /could not be read/);
        const full = [finding(1), ...Array.from({ length: FINDING_GROUP_MAX - 1 }, (_, i) => finding(100 + i, { same_as: id_of(1) })), finding(2)];
        assert.match(check([group(1, [2])], full)[0]!.error ?? '', /at most 100/);
        const { same_as: _a, ...old } = finding(1);
        const { same_as: _b, ...old_too } = finding(2);
        assert.match(check([group(1, [2])], [old, old_too])[0]!.error ?? '', /this bridge cannot group/);
    });
});

test('a file that is no grouping file says so, and quotes none of it', () => {
    const error = (text: string): string => {
        const read = read_grouping(text);
        return read.ok ? '' : read.error;
    };
    assert.equal(error('head: secret'), 'This file is not JSON.');
    assert.equal(error(''), 'This file is not JSON.');
    for (const other of ['[]', 'null', '{"groups": {}}', '{"groups": [], "secret": 1}']) assert.match(error(other), /^This is not a grouping file/);
    assert.equal(error('{"groups": []}'), 'This file has no groups.');
    assert.match(error(JSON.stringify({ groups: Array(GROUPING_FILE_MAX_GROUPS + 1).fill(0) })), /has 201 groups/);
});

describe('a stop halfway', () => {
    const file = [group(1, [2, 3], PULL), group(4, [5, 6, 7], OTHER_PULL), group(8, [9])];
    const nine = (): FindingRecord[] => Array.from({ length: 9 }, (_, i) => finding(i + 1));

    test('says which groups are applied, where it stopped and why, and the next APPLY sends only the rest', async () => {
        const store = nine();
        const first = bridge(store, 5);
        const stopped = await apply_groups(check(file, store), first.send);
        assert.deepEqual(stopped, { of: 3, done: [1], stopped: { number: 2, why: '1 of 3 joined, then it stopped. Not recorded: the store is full' } });
        assert.match(applied_line(stopped), /^Applied 1 of 3 groups \(1\), then stopped at group 2\. 1 of 3 joined.*the store is full\. APPLY goes on/);
        const left = check(file, store);
        assert.deepEqual(standings(left), ['applied', 'ready', 'ready']);
        assert.deepEqual(left[1]!.rows.map(({ says }) => says), ['is the main report', 'has joined', 'will join', 'will join']);
        const second = bridge(store);
        assert.deepEqual((await apply_groups(left, second.send)).stopped, null);
        assert.deepEqual(standings(check(file, store)), ['applied', 'applied', 'applied']);
        const all = [...first.sent, ...second.sent];
        assert.equal(new Set(all).size, all.length, 'nothing is sent twice');
        assert.equal(all.length, 8);
    });

    test('no answer is never told as applied, and a stop at the fix leaves only the fix', async () => {
        const store = nine();
        const stopped = await apply_groups(check(file, store), bridge(store, 3, 'unknown').send);
        assert.deepEqual([stopped.done, stopped.stopped], [[], { number: 1, why: 'Not confirmed: no answer' }]);
        assert.deepEqual(check(file, store)[0]!.commands.map((command) => command.do), ['send']);
    });

    test('a page that was hidden sent no more, within a group and between two', async () => {
        for (const [stop_at, done] of [[2, []], [4, [1]]] as const) {
            const store = nine();
            const stopped = await apply_groups(check(file, store), bridge(store, stop_at, 'hidden').send);
            assert.deepEqual(stopped.done, done);
            assert.match(stopped.stopped?.why ?? '', /hidden/);
        }
    });
});
