/**
 * The two starters: playbooks that most racks need, made from the saved directories the operator picks (`StarterOffer.vue`).
 * Each directory gets a step of its own, and no step waits for another.
 *
 * RUN APPROVES ONLY WHAT IS WRITTEN (`bridge/tldrack/playbooks/brief.py`). So an instruction names each change it makes on
 * the remote, also the short one of a step whose skill does the work: the skill's own text was never on the board.
 */
import { PLAYBOOK_TITLE_MAX, playbook_laid_out, type PlaybookStep } from '@tldrack/schemas/playbooks';
import { new_step_id } from './board-model.ts';
import type { Skills } from './playbooks-client.ts';

export interface Starter {
    title: string;
    about: string;
    /** The first word of each step's title, before its directory. */
    verb: string;
    /** The skill that does this work, where a directory has it. */
    skill: string;
    instruction: string;
    /** The instruction of a step that starts with `skill`. */
    with_skill: string;
    ask_first: boolean;
}

const NO_DEPLOY = 'Never deploy and never force-push. If a merge or a push would start a deploy here, ask first.';

export const STARTERS: readonly Starter[] = [
    {
        title: 'Update dependencies',
        about: 'List what is behind, agree on one plan, apply it and test what moved.',
        verb: 'Update',
        skill: 'deps-update',
        instruction: [
            'List the dependencies that are behind, each with the version here and the newest one. Mark the major updates.',
            'Propose one plan: what to update, in which order, and what to leave as it is and why. Wait for a yes.',
            'Then apply the plan and run the tests of what moved. Say what was updated and what the tests said.',
        ].join('\n'),
        with_skill:
            'Update the dependencies with the deps-update skill. List what is behind, propose one plan and wait for a yes. Then apply it and run the tests of what moved.',
        ask_first: true,
    },
    {
        title: 'Sync pull requests',
        about: 'Merge the open ones that are ready, resolve conflicts, and bring main up to date. It never deploys.',
        verb: 'Sync',
        skill: 'merge-prs',
        instruction: [
            'List the open pull requests of this repository. One is ready when it is no draft, its checks are green, its review is settled and it has no conflict.',
            'These are the changes to make on the remote, and there are no others:',
            '- Merge each pull request that is ready.',
            '- Where only a conflict holds one back, merge main into its branch, resolve the conflict, run the tests and push that branch. Merge the pull request once its checks are green. If it is not clear which side is right, ask.',
            '- At the end fetch, pull main and push main.',
            'Leave every other pull request as it is, and say why.',
            NO_DEPLOY,
        ].join('\n'),
        with_skill: `Sync the pull requests with the merge-prs skill. Merge the open ones that are ready. Resolve conflicts and push those branches. Then fetch, pull main and push main. Make no other change on the remote. ${NO_DEPLOY}`,
        ask_first: false,
    },
];

/** A directory's last part, or its last two where another picked one ends the same. Safe as a part of a title. */
function short_name(directory: string, picked: readonly string[]): string {
    const tail = (path: string, parts: number): string => path.split('/').filter(Boolean).slice(-parts).join('/');
    const alone = picked.filter((path) => tail(path, 1) === tail(directory, 1)).length === 1;
    return tail(directory, alone ? 1 : 2).replace(/[\p{C}\p{Zl}\p{Zp}]+/gu, ' ') || '/';
}

/** One step for each directory. `skills`: what each one has, as far as it is known. */
export function starter_steps(starter: Starter, directories: readonly string[], skills: ReadonlyMap<string, Skills>): PlaybookStep[] {
    return playbook_laid_out(
        directories.map((directory) => {
            // One that only some accounts have may be missing in the session that needs it.
            const found = skills.get(directory)?.some(({ name, partial }) => name === starter.skill && !partial);
            return {
                id: new_step_id(),
                kind: 'agent' as const,
                title: [...`${starter.verb} ${short_name(directory, directories)}`].slice(0, PLAYBOOK_TITLE_MAX).join('').trimEnd(),
                after: [],
                directory,
                instruction: found ? starter.with_skill : starter.instruction,
                skills: found ? [starter.skill] : [],
                ask_first: starter.ask_first,
                usual: [],
                caveats: [],
            };
        })
    );
}

/** The starter's title, numbered when it is taken. One that the operator has typed already stays. */
export function starter_title({ title }: Starter, now: string, taken: readonly string[]): string {
    if (!/^New playbook \d+$/.test(now)) return now;
    let name = title;
    for (let number = 2; taken.includes(name); number++) name = `${title} ${number}`;
    return name;
}
