<script setup lang="ts">
/** What one concern of a report says to check next, the task it is about and what it was read in (`ReviewReport.vue`). All of it is text. */
defineProps<{
    next: string;
    about: string;
    read_in: string;
}>();
</script>

<template>
    <p class="reviews__text"><b>Check next</b> {{ next }}</p>
    <p class="reviews__note">About: {{ about }}</p>
    <p class="reviews__note">Read in: {{ read_in }}</p>
</template>
