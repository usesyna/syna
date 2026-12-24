import { expect, test } from '@playwright/test'
import { createWorkspace, signInAdmin } from './support'

// What Word, Google Docs and Notion put on the clipboard, cut down to what matters.
const WORD = `<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word"><head><style><!-- p.MsoNormal {margin:0cm;} --></style></head><body lang=IT><!--StartFragment-->
<h1>Quarterly plan<o:p></o:p></h1>
<p class=MsoNormal>Sales grew by <b>12%</b> and <i>costs</i> fell.<o:p></o:p></p>
<p class=MsoListParagraphCxSpFirst style='text-indent:-18.0pt;mso-list:l0 level1 lfo1'><![if !supportLists]><span style='font-family:Symbol;mso-list:Ignore'>·<span style='font:7.0pt "Times New Roman"'>&nbsp;&nbsp;&nbsp; </span></span><![endif]>First point<o:p></o:p></p>
<p class=MsoListParagraphCxSpLast style='text-indent:-18.0pt;mso-list:l0 level1 lfo1'><![if !supportLists]><span style='font-family:Symbol;mso-list:Ignore'>·<span style='font:7.0pt "Times New Roman"'>&nbsp;&nbsp;&nbsp; </span></span><![endif]>Second point<o:p></o:p></p>
<table class=MsoTableGrid border=1><tr><td><p class=MsoNormal>Region</p></td><td><p class=MsoNormal>Total</p></td></tr><tr><td><p class=MsoNormal>North</p></td><td><p class=MsoNormal>40</p></td></tr></table>
<!--EndFragment--></body></html>`
const DOCS = `<meta charset='utf-8'><b style="font-weight:normal;" id="docs-internal-guid-1"><h2 dir="ltr"><span style="font-weight:400;">Meeting notes</span></h2><p dir="ltr"><span style="font-weight:400;">We </span><span style="font-weight:700;">agreed</span><span style="font-weight:400;"> on the date.</span></p><ul><li dir="ltr" aria-level="1"><p dir="ltr"><span style="font-weight:400;">Book the room</span></p></li><li dir="ltr" aria-level="1"><p dir="ltr"><span style="font-weight:400;">Write to Omar</span></p></li></ul></b>`
const NOTION = `<meta charset='utf-8'><!-- notionvc: 1 --><h3>Launch list</h3><ul><li>[x] Logo ready</li><li>[ ] Site online</li></ul><pre><code class="language-js">const a = 1</code></pre><blockquote>Ship it</blockquote>`

test('text copied from Word, Google Docs and Notion keeps its shape', async ({ page }) => {
  const { request } = page
  await signInAdmin(request)
  const workspace = await createWorkspace(request, 'Pasted', 'pasted')
  const projects = await (await request.get(`/api/v1/workspaces/${workspace.id}/projects`)).json()
  const made = await request.post(`/api/v1/projects/${projects[0].id}/pages`, {
    data: { title: 'Pasted' },
  })
  const { id } = await made.json()
  const read: Record<string, string[]> = {}
  for (const [name, html] of Object.entries({ WORD, DOCS, NOTION })) {
    await page.goto(`/w/pasted/p/${projects[0].slug}/pages/${id}`)
    const editor = page.locator('.syna-editor [contenteditable="true"]').first()
    await editor.click()
    await page.keyboard.press('ControlOrMeta+a')
    await page.keyboard.press('ControlOrMeta+a')
    await page.keyboard.press('Backspace')
    await editor.evaluate((element, value) => {
      const data = new DataTransfer()
      data.setData('text/html', value)
      data.setData('text/plain', new DOMParser().parseFromString(value, 'text/html').body.innerText)
      element.dispatchEvent(
        new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }),
      )
    }, html)
    await page.waitForTimeout(600)
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` })
    read[name] = await editor.evaluate((element) =>
      [...element.querySelectorAll<HTMLElement>('[data-content-type]')].map((block) => {
        const checked = block.querySelector<HTMLInputElement>('input[type=checkbox]')?.checked
        const text = block.innerText.replace(/\s+/g, ' ').trim()
        return `${block.dataset.contentType}${checked ? ':checked' : ''}|${text}`
      }),
    )
  }
  expect(read.WORD).toEqual([
    'heading|Quarterly plan',
    'paragraph|Sales grew by 12% and costs fell.',
    'bulletListItem|First point',
    'bulletListItem|Second point',
    'table|Region Total North 40',
  ])
  expect(read.DOCS).toEqual([
    'heading|Meeting notes',
    'paragraph|We agreed on the date.',
    'bulletListItem|Book the room',
    'bulletListItem|Write to Omar',
  ])
  expect(read.NOTION).toEqual([
    'heading|Launch list',
    'checkListItem:checked|Logo ready',
    'checkListItem|Site online',
    'codeBlock|const a = 1',
    'quote|Ship it',
  ])
})
