<script setup lang="ts">
import { Search, X } from "@lucide/vue";
import { useTemplateRef } from "vue";

import { useDialog } from "@/composables/useDialog";
import { ui } from "@/i18n";
import { UiIconButton } from "./ui";

defineProps<{
  open: boolean;
  titleId: string;
  title: string;
  eyebrow: string;
  closeLabel: string;
  backdropLabel?: string;
  applyLabel: string;
  panelClass?: string;
}>();
const emit = defineEmits<{ close: []; apply: [] }>();
const dialog = useTemplateRef<HTMLElement>("dialog");
useDialog(dialog, () => emit("close"), "input:not([type=hidden]), select");
</script>

<template>
  <Teleport to="body">
    <Transition name="advanced-query-fade">
      <button
        v-if="open"
        class="advanced-query-backdrop"
        type="button"
        tabindex="-1"
        :aria-label="backdropLabel || closeLabel"
        @click="emit('close')"
      ></button>
    </Transition>
    <Transition name="advanced-query-panel">
      <section
        v-if="open"
        ref="dialog"
        class="advanced-query-dialog"
        :class="panelClass"
        role="dialog"
        aria-modal="true"
        tabindex="-1"
        :aria-labelledby="titleId"
      >
        <header class="advanced-query-header">
          <div>
            <span class="eyebrow">{{ eyebrow }}</span>
            <h2 :id="titleId">{{ title }}</h2>
          </div>
          <div class="advanced-query-header-actions">
            <slot name="help" />
            <UiIconButton :label="closeLabel" @click="emit('close')">
              <X :size="18" aria-hidden="true" />
            </UiIconButton>
          </div>
        </header>
        <div class="advanced-query-content">
          <slot />
        </div>
        <footer class="advanced-query-footer">
          <button class="command-button command-button-muted" type="button" @click="emit('close')">{{ ui('cancel') }}</button>
          <button class="command-button" type="button" @click="emit('apply')">
            <Search :size="15" aria-hidden="true" />{{ applyLabel }}
          </button>
        </footer>
      </section>
    </Transition>
  </Teleport>
</template>
