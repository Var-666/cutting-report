<script setup lang="ts">
import { Button } from '@/components/ui/button'
import { ChevronRight, Folder } from '@lucide/vue'
import type { PropType } from 'vue'
import type { CuttingCatalog } from '@/types/cutting'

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
      <Button variant="ghost" size="icon-xs" v-if="hasChildren()" class="catalog-toggle" type="button" :aria-label="`${expandedIds.has(String(node.catalog_id)) ? '收起' : '展开'}${node.title}`" @click="emit('toggle', node)">
        <ChevronRight class="size-4 transition-transform" :class="{ 'rotate-90': expandedIds.has(String(node.catalog_id)) }" />
      </Button>
      <span v-else class="catalog-toggle-spacer" aria-hidden="true"></span>
      <Folder class="mr-2 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <Button variant="ghost" size="sm" class="catalog-label block shrink" type="button" :title="node.title" @click="emit('select', node)">{{ node.title }}</Button>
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
.catalog-node-row { display:flex; align-items:center; min-height:34px; padding:var(--space-half) 5px var(--space-half) var(--space-half); border-radius:var(--radius-md); transition:background-color var(--motion-control); }
.catalog-node-row:hover { background:var(--theme-hover-color); }
.catalog-node-row.selected { background:var(--secondary); color:var(--secondary-foreground); }
.catalog-toggle,.catalog-toggle-spacer { width:24px; height:28px; flex:none; }
.catalog-toggle { display:grid; place-items:center; padding:0; border:0; color:var(--text-color-2); background:transparent; cursor:pointer; }
.catalog-label { min-width:0; overflow:hidden; padding:var(--gap-compact) var(--space-half); border:0; color:var(--text-color-1); background:transparent; text-align:left; text-overflow:ellipsis; white-space:nowrap; cursor:pointer; font-size:var(--font-control); }
.catalog-node-row.selected .catalog-label { color:inherit; font-weight:500; }
</style>
