import type { Idea, MapRecord } from '@tldrack/schemas/project-map.ts';

/** The word for the state of an idea, in IDEAS, on the path and in a list of records. A session's draft waits to be taken: it is no open question. */
export function idea_word(state: Idea['state']): string {
    return state === 'proposed' ? 'Draft' : state;
}

/** What a record is, and how it stands. */
export function record_words(record: MapRecord): string {
    if (record.kind === 'result') return record.proof.kind;
    return record.kind + ' · ' + (record.kind === 'idea' ? idea_word(record.state) : record.state);
}
