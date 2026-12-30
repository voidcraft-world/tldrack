<script setup lang="ts">
/** The caveats and the sub-steps that a step's agents wrote down, of a run or of one round of it. */
import type { PlaybookRunStep } from '@tldrack/schemas/playbooks';

/** `level`: of its headings. Under a round they are one below that of the rounds. */
withDefaults(defineProps<{ caveats: PlaybookRunStep['caveats']; sub_steps: PlaybookRunStep['sub_steps']; level?: 2 | 3 }>(), { level: 2 });
</script>

<template>
    <template v-if="caveats.length">
        <component :is="'h' + level">Caveats · {{ caveats.length }}</component>
        <ul>
            <li v-for="(caveat, index) in caveats" :key="index">{{ caveat.text }} <b v-if="caveat.again">next run too</b></li>
        </ul>
    </template>
    <template v-if="sub_steps.length">
        <component :is="'h' + level">Sub-steps · {{ sub_steps.length }}</component>
        <ol>
            <li v-for="sub in sub_steps" :key="sub.n">
                <b>{{ sub.state }}</b> {{ sub.text }}
            </li>
        </ol>
    </template>
</template>

<style scoped>
h3 {
    margin: 12px 0 0;
    font-size: 13px;
}
ol,
ul {
    margin: 8px 0;
    padding-left: 22px;
}
li {
    margin-bottom: 8px;
}
ul li::marker {
    color: var(--warn);
}
b {
    text-transform: uppercase;
    font: 600 12px var(--fui-mono);
    color: var(--accent);
}
ul b {
    display: block;
    margin-top: 4px;
}
</style>
