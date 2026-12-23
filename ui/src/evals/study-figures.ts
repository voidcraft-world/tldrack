import type { StudyBlock, StudyBlockName } from '@tldrack/schemas/study-results.ts';

// The order also picks the default when a study compares systems several ways.
export const STUDY_FIGURES = {
    'missed-work': ['ensembles', 'models', 'routing'],
    gap: ['gap'],
    'learning-curve': ['learning_curve'],
    questions: ['questions'],
    resources: ['resources'],
} as const satisfies Record<string, readonly StudyBlockName[]>;

export type StudyFigure = keyof typeof STUDY_FIGURES;

export function figure_blocks(blocks: StudyBlock[], figure: StudyFigure): StudyBlock[] {
    return STUDY_FIGURES[figure].flatMap((kind) =>
        blocks
            .filter((b) => b.block === kind)
            .sort(
                (a, b) =>
                    Number('dataset' in b && b.dataset.kind === 'operator_graded') -
                    Number('dataset' in a && a.dataset.kind === 'operator_graded')
            )
    );
}
