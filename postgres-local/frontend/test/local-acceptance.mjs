// Browser fixture only. The runner owns the isolated, already signed-in page.
// Freeze the displayed results before opening the independent reference.
import assert from 'node:assert/strict'

export async function snapshotLedger(page, projectTitle, cutoff, extend) {
  const location = new URL(page.url())
  assert.ok(['localhost', '127.0.0.1'].includes(location.hostname), 'Local acceptance only')
  assert.ok(projectTitle.trim() && /^\d{4}-\d{2}-\d{2}$/.test(cutoff))
  const view = page.locator('main[data-view=checks]')
  await view.locator('[data-origin] tbody tr').first().waitFor()
  const snapshot = await view.evaluate(el => ({
    project: document.querySelector('#projectSelect option:checked')?.textContent,
    modules: document.querySelectorAll('aside button[data-id]').length,
    date: el.querySelector('[data-cut]')?.getAttribute('value'),
    extension: el.querySelector('[data-extend]')?.hasAttribute('checked'),
    cells: Array.from(el.querySelectorAll('[data-origin] tbody tr'), tr =>
      Array.from(tr.cells, cell => cell.innerText))
  }))
  assert.equal(snapshot.project, projectTitle)
  assert.equal(snapshot.modules, 11)
  assert.equal(snapshot.date, cutoff)
  assert.equal(snapshot.extension, extend)
  assert.ok(snapshot.cells.length > 0 && snapshot.cells.every(row =>
    row.length >= 7 && row[0].trim() && !/undefined|NaN/.test(row.join(' '))))
  return Object.freeze(snapshot.cells.map(row => Object.freeze(row)))
}

// Use the ordinary picker, upload confirmation and linked screens. This helper
// never posts to a business API or starts a processing job directly.
export async function followFixture(page, project, id) {
  async function check() {
    assert.equal(new URL(page.url()).origin,'https://localhost:19200')
    assert.equal(await page.locator('#projectSelect').inputValue(), id)
    assert.equal(await page.locator('#projectSelect option:checked').innerText(), project)
    assert.equal(await page.locator('aside button[data-id]').count(),11)
    assert.match(await page.locator('header .identity').innerText(),/经办人/)
  }
  async function go(key) {
    await check()
    if (!await page.locator('main[data-view='+key+'] h1').count()) {
      await page.locator('aside button[data-id='+key+']').click()
    }
    await page.waitForSelector('main[data-view='+key+'] h1')
    await check()
  }
  async function submit(files, {localOnly=true, duplicate=false}={}) {
    assert.ok(files.length>0 && files.length<=5)
    await go('files')
    await page.locator('button[data-action=upload]:not([data-id]),button[data-action=upload][data-id=""]').first().click()
    const policy=page.locator('dialog [name=skipMinutes]')
    if (localOnly) await policy.check()
    assert.equal(await policy.isChecked(),localOnly)
    const picker=page.waitForEvent('filechooser')
    await page.click('#pickFiles')
    await (await picker).setFiles(files)
    await page.locator('#startImport:enabled').waitFor()
    assert.ok((await page.innerText('#caseSummary')).includes('已选 '+files.length+' 份'))
    await check()
    await page.click('#startImport')
    await page.locator('#finishImport:enabled').filter({hasText:'完成并查看'}).waitFor({timeout:90000})
    const receipt=(await page.innerText('#caseSummary')).replace(/\s+/g,' ')
    assert.ok(receipt.includes('已处理 '+files.length+' / '+files.length+' 份'))
    assert.ok(receipt.includes('新增 '+(duplicate?0:files.length)+' 合并来源 0 已收录 '+(duplicate?files.length:0)+' 失败 0'),receipt)
    await page.click('#finishImport')
    await page.waitForSelector('dialog[open]',{state:'hidden'})
    await check()
    return receipt
  }
  async function snapshot() {
    await check()
    const panel=page.locator('#currentWork')
    await panel.locator('[data-work-list="0"][aria-pressed=true]').waitFor()
    const count=Number((await panel.locator('[data-work-list="0"]').innerText()).split('·').pop())
    const rows=panel.locator('[data-follow-task]')
    const ids=await rows.evaluateAll(items=>items.map(el=>el.dataset.followTask))
    assert.equal(ids.length,count)
    assert.equal(new Set(ids).size,count)
    const entries=await page.locator('#followHistory [data-follow-entry]').evaluateAll(items=>items.map(el=>el.dataset.followEntry))
    assert.equal(new Set(entries).size,entries.length)
    return {count,ids:ids.sort(),entries:entries.sort()}
  }
  await check()
  return {go,submit,snapshot,check}
}
