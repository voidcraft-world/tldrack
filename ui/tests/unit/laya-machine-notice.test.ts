import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { agent_message_source } from '../../src/laya-review/agent-markdown.ts';
import { read_notice } from '../../src/laya-review/machine-notice.ts';
import { wake_summary } from '../../src/laya-review/turn-context.ts';

// A message the harness typed, read into its line and its folds (machine-notice.ts owns the format and why).

const reminder = (text: string) => `<system-reminder>\n${text}\n\n</system-reminder>`;
const note = (inside: string, after = '') => `<task-notification>\n${inside}\n</task-notification>${after ? `\n${after}` : ''}`;
const CHECKS = '<summary>Workspace checks failed</summary>';
const labels = (text: string) => read_notice(text)?.folds.map((f) => f.label);

describe('read_notice', () => {
    it('reads nothing into a message the harness did not type', () => {
        for (const t of [null, undefined, '', 'The key is built.', 'About `<task-notification>`: it wakes the agent.', reminder('a hook')]) {
            assert.equal(read_notice(t), null);
        }
    });

    it('a failed hook is its summary, with the whole output folded and no tag left', () => {
        const output = 'Stop hook blocking error from command "checks": failed\nsrc/a.ts: error TS2322\n    at b.ts:4';
        assert.deepEqual(read_notice(note(CHECKS, reminder(output))), {
            summary: 'Workspace checks failed',
            event: null,
            folds: [
                { key: 'output', label: 'HOOK OUTPUT · 3 lines', title: 'What the hook printed for the agent: press to show it', text: output },
            ],
        });
    });

    it('text after the notification that no hook printed says so', () => {
        assert.deepEqual(labels(note(CHECKS, reminder('The date changed.'))), ['SYSTEM TEXT · 1 line']);
        assert.deepEqual(labels(note(CHECKS, 'The date changed.')), ['SYSTEM TEXT · 1 line']);
    });

    it('keeps every field it does not name, folded, in order', () => {
        const got = read_notice(
            note('<task-id>t1</task-id>\n<status>completed</status>\n<summary>Background\n command done</summary>\n<usage>\n  <tokens>9</tokens>\n</usage>')
        );
        assert.equal(got?.summary, 'Background command done');
        assert.deepEqual(got?.folds.map((f) => [f.key, f.text]), [
            ['details', '<task-id>t1</task-id>\n<status>completed</status>\n<usage>\n  <tokens>9</tokens>\n</usage>'],
        ]);
    });

    it('a short event reads in place, a long one folds', () => {
        assert.equal(read_notice(note(`${CHECKS}\n<event>12 passed</event>`))?.event, '12 passed');
        const long = 'one\ntwo\nthree\nfour';
        const got = read_notice(note(`${CHECKS}\n<event>${long}</event>`));
        assert.equal(got?.event, null);
        assert.deepEqual(got?.folds.map((f) => [f.label, f.text]), [['EVENT · 4 lines', long]]);
    });

    it('a report may quote every tag, and what follows it stays its own fold', () => {
        const report = 'It printed </result> and </task-notification>.\nThen <summary>not this</summary>.';
        const got = read_notice(note(`${CHECKS}\n<result>${report}</result>\n<usage>9</usage>`, reminder('Stop hook error')));
        assert.equal(got?.summary, 'Workspace checks failed');
        assert.deepEqual(got?.folds.map((f) => [f.key, f.text]), [
            ['report', report],
            ['output', 'Stop hook error'],
            ['details', '<usage>9</usage>'],
        ]);
    });

    it('a result tag that only a hook printed is output, not a report', () => {
        const output = 'Stop hook error: expected <result>1</result>';
        assert.deepEqual(read_notice(note(CHECKS, reminder(output)))?.folds.map((f) => [f.key, f.text]), [['output', output]]);
    });

    it('a summary may name the result tag', () => {
        const line = 'Background command "Count <result> tags" completed';
        const got = read_notice(note(`<summary>${line}</summary>\n<result>Nine.</result>`));
        assert.equal(got?.summary, line);
        assert.deepEqual(got?.folds.map((f) => [f.key, f.text]), [['report', 'Nine.']]);
        assert.deepEqual(read_notice(note(`<summary>${line}</summary>`)), { summary: line, event: null, folds: [] });
    });

    it('reads past the newer harness’s preamble and keeps it, but not past anyone’s words', () => {
        const preamble = '[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated event.';
        const got = read_notice(`${preamble}\n\n${note(`<task-id>t1</task-id>\n${CHECKS}`)}`);
        assert.equal(got?.summary, 'Workspace checks failed');
        assert.deepEqual(got?.folds.map((f) => [f.key, f.text]), [['details', `${preamble}\n<task-id>t1</task-id>`]]);
        assert.equal(read_notice(`why did this wake you?\n${note(CHECKS)}`), null);
        assert.equal(read_notice(preamble), null);
    });

    it('a clipped message counts at least what is there', () => {
        assert.deepEqual(labels(`${note(CHECKS)}\n<system-reminder>\nStop hook error\na.ts\nb.t`), ['HOOK OUTPUT · 3+ lines']);
        assert.deepEqual(labels(`<task-notification>\n${CHECKS}\n<result># Found\nhalf a li`), ['REPORT · 2+ lines']);
        assert.deepEqual(read_notice('<task-notification>\n<task-id>t1'), {
            summary: null,
            event: null,
            folds: [
                { key: 'details', label: 'DETAILS · 1+ lines', title: 'The rest of the notification: press to show it', text: '<task-id>t1' },
            ],
        });
    });
});

describe('the readers beside it', () => {
    it('the wake note takes the same line', () => {
        assert.equal(wake_summary(note(CHECKS, reminder('Stop hook error'))), 'Workspace checks failed');
        assert.equal(wake_summary('please fix the checks'), null);
    });

    it('a report held in JSON renders as the markdown in it, and markdown as itself', () => {
        const source = (text: string) => agent_message_source(text, null, { whole: true, report: true }).source;
        assert.equal(source('{"ok":true,"text":"## Found\\n\\n| a |\\n|---|\\n| 1 |"}'), 'ok `true`\n\n## Found\n\n| a |\n|---|\n| 1 |');
        assert.equal(source('## Found\n\nOne.'), '## Found\n\nOne.');
        assert.equal(agent_message_source('{"text":"a\\nb"}', null, { whole: true }).source, '{"text":"a\\nb"}');
    });
});
