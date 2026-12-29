<script setup lang="ts">
defineProps<{ icon: string; label: string; caption?: boolean; hint?: string }>();
</script>

<template>
    <button type="button" class="board-btn tool" :title="hint ?? label" :aria-label="label">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icon" /></svg>
        <span :class="{ hidden: !caption }">{{ label }}</span>
    </button>
</template>

<style scoped>
button.tool {
    --tone: var(--accent);
    color: var(--tone);
    background: color-mix(in srgb, var(--tone) 6%, var(--paper));
    border: 1px solid color-mix(in srgb, var(--tone) 32%, transparent);
    border-radius: 6px;
    padding: 6px 7px;
    justify-content: center;
    gap: 5px;
    line-height: 1.2;
    font-family: inherit;
    font-size: 13px;
    font-weight: 600;
    text-transform: none;
    letter-spacing: normal;
}
.tool.action {
    --tone: var(--good);
}
.tool.danger {
    --tone: var(--danger);
}
.tool.secondary {
    --tone: var(--you);
}
.tool.store {
    --tone: var(--warn);
}
.tool:hover:not(:disabled),
.tool[aria-pressed='true'] {
    background: color-mix(in srgb, var(--tone) 16%, var(--paper));
    border-color: var(--tone);
    box-shadow: none;
}
.tool.action.primary {
    background: var(--good);
    color: var(--paper);
    padding-inline: 12px;
}
.tool.action.primary:hover:not(:disabled) {
    filter: brightness(1.1);
}
svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
    flex: none;
}
.hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
</style>
