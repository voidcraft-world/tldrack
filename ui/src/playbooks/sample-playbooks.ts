import { PLAYBOOK_FORMAT, playbook_written_schema, type PlaybookWritten } from '@tldrack/schemas/playbooks';
import type { Book } from './board-model.ts';

export const directories = ['/garden/fern', '/garden/moss', '/garden/cedar'];
const [fern, moss, cedar] = directories;

function sample(title: string, steps: PlaybookWritten['steps']) {
    return playbook_written_schema.parse({ format: PLAYBOOK_FORMAT, title, steps });
}

export const books: Book[] = [
    {
        body: sample('Update dependencies', [
            {
                id: 'fern',
                kind: 'agent',
                title: 'Update the client',
                directory: fern,
                instruction: 'Check for minor updates. Refresh the lockfile and run the client tests.',
                skills: ['check-deps'],
                ask_first: true,
            },
            {
                id: 'moss',
                kind: 'agent',
                title: 'Update the server',
                directory: moss,
                instruction: 'Update the server packages and check for API changes.',
                skills: ['check-deps'],
            },
            { id: 'review', kind: 'you', title: 'Review both changes', after: ['fern', 'moss'], position: { x: 360, y: 80 } },
        ]),
    },
    {
        body: sample('Sync pull requests', [
            { id: 'fern', kind: 'agent', title: 'Sync the client', directory: fern, instruction: 'Refresh open client pull requests.' },
            {
                id: 'moss',
                kind: 'agent',
                title: 'Sync the server',
                directory: moss,
                instruction: 'Check the server branches against main and run the tests.',
            },
            {
                id: 'cedar',
                kind: 'agent',
                title: 'Sync the docs',
                directory: cedar,
                instruction: 'Check for stale documentation changes and flag conflicts.',
            },
            { id: 'review', kind: 'you', title: 'Check all three lists', after: ['fern', 'moss', 'cedar'], position: { x: 360, y: 160 } },
        ]),
        run: {
            fern: { state: 'done', needs: null, line: null, sub_steps: [] },
            moss: {
                state: 'running',
                needs: null,
                line: null,
                sub_steps: [
                    { n: 1, text: 'Compare branches', state: 'done' },
                    { n: 2, text: 'Run server tests', state: 'doing' },
                ],
            },
            cedar: { state: 'running', needs: 'asks', line: 'Keep the new setup guide or the old one?', sub_steps: [] },
            review: { state: 'waiting', needs: null, line: null, sub_steps: [] },
        },
    },
];
