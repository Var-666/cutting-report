// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import CatalogTreeNode from '@/components/dispatch/CatalogTreeNode.vue'

test('目录开关只切换展开状态，选择子目录保留子节点身份', async () => {
  const child = { catalog_id: 'part', title: '零件' }
  const node = { catalog_id: 'ship', title: '船体', children: [child] }
  const tree = mount(CatalogTreeNode, { props: { node, expandedIds: new Set<string>() } })
  expect(tree.attributes('aria-expanded')).toBe('false')
  await tree.get('button[aria-label="展开船体"]').trigger('click')
  expect(tree.emitted('toggle')).toEqual([[node]])
  expect(tree.emitted('select')).toBeUndefined()

  await tree.setProps({ expandedIds: new Set([node.catalog_id]) })
  expect(tree.attributes('aria-expanded')).toBe('true')
  await tree.get('button[title="零件"]').trigger('click')
  expect(tree.emitted('select')).toEqual([[child]])
  await tree.get('button[aria-label="收起船体"]').trigger('click')
  expect(tree.emitted('toggle')).toEqual([[node], [node]])
  tree.unmount()
})
