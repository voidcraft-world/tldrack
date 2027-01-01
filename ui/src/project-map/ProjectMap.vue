<script setup lang="ts">
import { defineAsyncComponent, h, provide, shallowRef } from 'vue';
import ProjectMapPage from './ProjectMapPage.vue';
import { SPACE_LINK, space_link } from './space-link.ts';

provide(SPACE_LINK, space_link());
const retry = shallowRef<() => void>();
const MapScene = defineAsyncComponent({
    loader: () => import('./MapScene.vue'),
    delay: 0,
    loadingComponent: () =>
        retry.value
            ? h('p', { role: 'status' }, ['Could not load 3D. ', h('button', { onClick: retry.value }, 'Retry')])
            : h('p', { role: 'status' }, 'Loading 3D…'),
    onError(_, again) {
        retry.value = () => {
            retry.value = undefined;
            again();
        };
    },
});
</script>

<template>
    <ProjectMapPage>
        <template #split="props">
            <MapScene v-bind="props" />
        </template>
    </ProjectMapPage>
</template>
