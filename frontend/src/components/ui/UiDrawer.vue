<script setup lang="ts">
import { X } from "@lucide/vue";
import { computed, useTemplateRef } from "vue";
import { useI18n } from "vue-i18n";

import { useDialog } from "@/composables/useDialog";
import UiIconButton from "./UiIconButton.vue";

const props = withDefaults(defineProps<{
  open: boolean;
  title: string;
  eyebrow?: string;
  titleId?: string;
  closeLabel?: string;
  backdropLabel?: string;
  widthClass?: string;
}>(), {
  titleId: "ui-drawer-title",
  closeLabel: undefined,
  widthClass: "",
});

const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const resolvedCloseLabel = computed(() => props.closeLabel || t("common.close"));

const panel = useTemplateRef<HTMLElement>("panel");
useDialog(panel, () => emit("close"));
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <button v-if="open" class="drawer-backdrop" type="button" tabindex="-1" :aria-label="backdropLabel || resolvedCloseLabel" @click="emit('close')"></button>
    </Transition>
    <Transition name="drawer-panel">
      <aside v-if="open" ref="panel" tabindex="-1" class="detail-drawer" :class="widthClass" role="dialog" aria-modal="true" :aria-labelledby="titleId">
        <header class="drawer-header">
          <div><span class="eyebrow">{{ eyebrow ?? t("ui.details") }}</span><h2 :id="titleId">{{ title }}</h2></div>
          <div class="drawer-actions">
            <slot name="actions" />
            <UiIconButton :label="resolvedCloseLabel" @click="emit('close')">
              <slot name="close-icon"><X :size="18" aria-hidden="true" /></slot>
            </UiIconButton>
          </div>
        </header>
        <slot />
      </aside>
    </Transition>
  </Teleport>
</template>
