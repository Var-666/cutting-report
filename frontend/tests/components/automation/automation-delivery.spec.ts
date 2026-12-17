// @vitest-environment jsdom

import assert from 'node:assert/strict'
import { flushPromises as flushAutomation } from '@vue/test-utils'
import { test } from 'vitest'
import { mountAutomation, delivery } from './automation-test-fixtures'

test('automation search rejects stale results and preserves the applied query on failure', async () => {
  const { state, calls, hold } = await mountAutomation()
  hold()
  state.deliverySearch.value = 'old'
  const old = state.searchDeliveries()
  state.deliverySearch.value = 'new'
  const current = state.searchDeliveries()
  const previous = calls.emails.at(-2)
  const latest = calls.emails.at(-1)
  assert.ok(previous && latest)
  assert.equal(previous.signal.aborted, true)
  latest.resolve()
  await current
  previous.resolve()
  await old
  assert.equal(state.appliedDeliverySearch.value, 'new')
  state.deliverySearch.value = 'failed'
  const failure = state.searchDeliveries()
  const failed = calls.emails.at(-1)
  assert.ok(failed)
  failed.reject(new Error('search failed'))
  await failure
  assert.equal(state.appliedDeliverySearch.value, 'new')
  assert.ok(state.error.value?.includes('search failed'))
})

test('email paging: latest request wins and page is committed together with records', async () => {
  const { state, calls, hold } = await mountAutomation()
  hold()
  const second = state.loadDeliveries(2)
  const third = state.loadDeliveries(3)
  assert.equal(state.deliveryPage.value, 1)
  assert.equal(state.deliveries.value[0].delivery_id, 'page-1')
  assert.equal(calls.emails[1].signal.aborted, true)
  calls.emails[2].resolve(); await third
  calls.emails[1].resolve(); await second
  assert.equal(state.deliveryPage.value, 3)
  assert.equal(state.deliveries.value[0].delivery_id, 'page-3')
  assert.equal(state.deliveryLoading.value, false)
  assert.deepEqual(calls.emails.map(call => call.pageSize), [10, 10, 10])
})

test('email paging: repeated clicks and invalid targets are ignored; failure keeps the applied page', async () => {
  const { state, calls, hold } = await mountAutomation()
  hold()
  const pending = state.changeDeliveryPage(2)
  state.changeDeliveryPage(3)
  assert.equal(calls.emails.length, 2)
  calls.emails[1].reject(new Error('email read failed')); await pending
  assert.equal(state.deliveryPage.value, 1)
  assert.equal(state.deliveries.value[0].delivery_id, 'page-1')
  assert.ok(state.error.value?.includes('email read failed'))
  state.changeDeliveryPage(0); state.changeDeliveryPage(7); state.changeDeliveryPage(1)
  assert.equal(calls.emails.length, 2)
})

test('email paging: a shrinking final page is re-read at a valid page, including zero records', async () => {
  const { state, calls, hold } = await mountAutomation()
  await state.changeDeliveryPage(3)
  hold()
  const pending = state.loadDeliveries()
  calls.emails[2].resolve(11)
  await flushAutomation()
  assert.equal(calls.emails[3].page, 2)
  assert.equal(state.deliveryPage.value, 3, 'keep the valid old page until replacement succeeds')
  calls.emails[3].resolve(0)
  await flushAutomation()
  assert.equal(calls.emails[4].page, 1)
  calls.emails[4].resolve(0); await pending
  assert.equal(state.deliveryPage.value, 1)
  assert.equal(state.pageCount.value, 1)
  assert.deepEqual(state.deliveries.value, [])
})

test('email paging: unmount cancels reads and ignores late failures', async () => {
  const { state, calls, hold, unmount } = await mountAutomation()
  hold()
  const pending = state.loadDeliveries(2)
  unmount()
  assert.equal(calls.emails[1].signal.aborted, true)
  calls.emails[1].reject(new Error('late')); await pending
  assert.equal(state.deliveryPage.value, 1)
  assert.equal(state.error.value, '')
})

test('automation delivery review preserves a dirty draft when switching is cancelled and rebinds refreshed records', async () => {
  let accepted = false
  const { state } = await mountAutomation({ confirm: async () => accepted })
  const original = delivery('page-1', '待核对记录')
  await state.openDelivery(original)
  state.resolutionDirty.value = true
  await state.openDelivery(delivery('other'))
  assert.equal(state.selectedDelivery.value?.delivery_id, 'page-1')
  assert.equal(state.resolutionDirty.value, true)
  accepted = true
  await state.openDelivery(delivery('other'))
  assert.equal(state.selectedDelivery.value?.delivery_id, 'other')
  assert.equal(state.resolutionDirty.value, false)
  await state.openDelivery(original)
  await state.deliveryResolved()
  assert.equal(state.selectedDelivery.value, state.deliveries.value[0])
})
