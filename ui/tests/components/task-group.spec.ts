import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import TaskGroupBar from '../../src/agent-rack/TaskGroupBar.vue';
import TaskGroupDisclosure from '../../src/agent-rack/TaskGroupDisclosure.vue';
import type { TaskGroup } from '../../src/agent-rack/task-groups.ts';

const group: TaskGroup = {
    id: 'first',
    label: 'Review',
    parent_id: 'parent',
    parent_session: 'lead',
    auto_pr: false,
    sealed: true,
    percent: 50,
    total: 1,
    ready: 0,
    opened: 0,
    blockers: 1,
    phase: 'blocked',
    workers: [{ branch: 'work', session: 'worker', stage: 'blocked', note: '', error: 'Try again', pr_status: 'error', pr_url: null }],
};

test('the disclosure counts blockers and switching actions disarms the previous confirmation', async () => {
    const view = mount(TaskGroupDisclosure, { props: { groups: [], disabled: false } });
    expect(view.find('details').exists()).toBe(false);
    await view.setProps({ groups: [group, { ...group, id: 'second' }] });
    expect(view.get('summary').text()).toContain('2 blocked');
    const [resume, retry] = view.findAll('button');
    await resume.trigger('click');
    expect(resume.text()).toBe('Resume auto PR?');
    await retry.trigger('click');
    expect(resume.text()).toBe('Resume auto PR');
    expect(retry.text()).toBe('Retry PRs?');
    expect(view.emitted('control')).toBeUndefined();
    await retry.trigger('click');
    expect(view.emitted('control')).toEqual([[group.id, 'retry']]);
    expect(retry.text()).toBe('Retry PRs');
});

test('progress is labelled, pause is immediate and completion removes the pause action', async () => {
    const view = mount(TaskGroupBar, { props: { group: { ...group, auto_pr: true } } });
    expect(view.get('[role="progressbar"]').attributes()).toMatchObject({ 'aria-label': 'Review milestones', 'aria-valuenow': '50' });
    await view.get('button').trigger('click');
    expect(view.emitted('control')).toEqual([[group.id, 'pause']]);
    await view.setProps({ group: { ...group, phase: 'complete', blockers: 0, workers: [{ ...group.workers[0], error: null }] } });
    expect(view.find('button').exists()).toBe(false);
});
