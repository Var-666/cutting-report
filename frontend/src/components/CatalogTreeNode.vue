<script setup lang="ts">
import type { PropType } from 'vue'
import type { CuttingCatalog } from '../types/cutting'

defineOptions({ name: 'CatalogTreeNode' })

const props = defineProps({
  node: { type: Object as PropType<CuttingCatalog>, required: true },
  selectedId: { type: String, default: '' },
  expandedIds: { type: Object as PropType<Set<string>>, required: true },
})
const emit = defineEmits<{ select: [node: CuttingCatalog]; toggle: [node: CuttingCatalog] }>()

const hasChildren = () => Boolean(props.node.children?.length)
</script>

<template>
  <li class="catalog-node" role="treeitem" :aria-expanded="hasChildren() ? expandedIds.has(String(node.catalog_id)) : undefined">
    <div class="catalog-node-row" :class="{ selected: String(node.catalog_id) === selectedId }">
      <button v-if="hasChildren()" class="catalog-toggle" type="button" :aria-label="`${expandedIds.has(String(node.catalog_id)) ? '收起' : '展开'}${node.title}`" @click="emit('toggle', node)">
        <span :class="{ expanded: expandedIds.has(String(node.catalog_id)) }">›</span>
      </button>
      <span v-else class="catalog-toggle-spacer" aria-hidden="true"></span>
      <span class="dispatch-folder catalog-folder" aria-hidden="true"></span>
      <button class="catalog-label" type="button" :title="node.title" @click="emit('select', node)">{{ node.title }}</button>
    </div>
    <ul v-if="hasChildren() && expandedIds.has(String(node.catalog_id))" class="catalog-children" role="group">
      <CatalogTreeNode
        v-for="child in node.children"
        :key="child.catalog_id"
        :node="child"
        :selected-id="selectedId"
        :expanded-ids="expandedIds"
        @select="emit('select', $event)"
        @toggle="emit('toggle', $event)"
      />
    </ul>
  </li>
</template>

<style scoped>
.catalog-node,.catalog-children { margin:0; padding:0; list-style:none; }
.catalog-children { margin-left:var(--inset-roomy); border-left:var(--border-width) solid var(--theme-border-color); }
.catalog-node-row { display:flex; align-items:center; min-height:34px; padding:var(--space-half) 5px var(--space-half) var(--space-half); border-radius:var(--radius-small); }
.catalog-node-row:hover { background:var(--theme-hover-color); }
.catalog-node-row.selected { background:rgb(var(--info-color) / .1); box-shadow:var(--dispatch-selection-shadow); }
.catalog-toggle,.catalog-toggle-spacer { width:24px; height:28px; flex:none; }
.catalog-toggle { display:grid; place-items:center; padding:0; border:0; color:var(--text-color-2); background:transparent; cursor:pointer; }
.catalog-toggle span { display:block; font-size:20px; line-height:1; transform:rotate(0); transition:transform .15s ease; }
.catalog-toggle span.expanded { transform:rotate(90deg); }
.catalog-folder { width:17px; height:12px; margin-right:var(--gap-action); }
.catalog-folder::before { width:8px; }
.catalog-label { min-width:0; overflow:hidden; padding:var(--gap-compact) var(--space-half); border:0; color:var(--text-color-1); background:transparent; text-align:left; text-overflow:ellipsis; white-space:nowrap; cursor:pointer; font-size:var(--font-control); }
.catalog-node-row.selected .catalog-label { color:var(--text-color-1); font-weight:700; }
</style>
