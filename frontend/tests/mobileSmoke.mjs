// Start tests/preview_ui.py first. This suite never opens the production site or an existing browser profile.
import { chromium } from 'playwright-core';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
const exe = process.env.BROWSER_EXE || ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe','/usr/bin/chromium'].find(existsSync);
if (!exe) throw new Error('Set BROWSER_EXE to a Chromium/Edge executable');
const origin = 'http://127.0.0.1:18744';
const out = process.env.UI_SCREENSHOTS;
if (out) mkdirSync(out, {recursive:true});
const browser = await chromium.launch({executablePath:exe, headless:true});
try {
  for (const [width,height] of [[320,740],[375,812],[768,1024],[1280,850]]) {
    const mobile = width <= 768;
    const ctx = await browser.newContext({viewport:{width,height},isMobile:mobile, hasTouch:mobile, reducedMotion:'reduce'});
    await ctx.route('**/*', r => new URL(r.request().url()).origin === origin ? r.continue() : r.abort());
    const page = await ctx.newPage();
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(origin);
    const workSearch = page.getByRole('searchbox',{name:/全库/});
    await workSearch.waitFor();
    assert.equal(await page.locator('.work-card').count(),24);
    assert.equal(await page.locator('.work-grid').evaluate(e=>getComputedStyle(e).gridTemplateColumns.split(' ').length) === 2, width <= 375);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    if (width === 375 && out) await page.screenshot({path:resolve(out,'comic-library-mobile.png')});
    await page.getByRole('button',{name:'下一页',exact:true}).click();
    assert.match(await page.locator('.pager').innerText(),/2\s*\/\s*4/);
    await workSearch.fill('不存在的卷目');
    await page.getByRole('heading',{name:'没有找到作品'}).waitFor();
    await page.getByRole('button',{name:'查看全部作品'}).click();
    await workSearch.fill('灯市夜行');
    await page.locator('.work-card[data-series-id="lantern"]').click();
    const detail = page.getByRole('dialog',{name:'灯市夜行'});
    await detail.waitFor();
    await detail.getByRole('searchbox').fill('寻灯');
    assert.equal(await detail.locator('.volume-row').count(),1);
    await detail.getByRole('button',{name:/阅读第 2 卷/}).click();
    await page.waitForFunction(()=>document.querySelector('.nar-badge')?.textContent.includes('第 1 幕'));
    if (mobile) {
      await page.getByRole('button',{name:'切换条漫'}).click();
      await page.getByRole('region',{name:'条漫长卷'}).waitFor();
      await page.locator('.mobile-reader-controls').getByRole('button',{name:'下一幕'}).click();
      await page.waitForFunction(()=>document.querySelector('.nar-badge')?.textContent.includes('第 2 幕'));
      assert.equal(await page.evaluate(()=>{
        const c=document.querySelector('.mobile-reader-controls').getBoundingClientRect(), n=document.querySelector('.mobile-bottom-nav').getBoundingClientRect(); return c.bottom <= n.top+1 && n.bottom<=innerHeight+1;
      }),true);
    } else await page.getByRole('button',{name:'下一幕',exact:true}).click();
    await page.locator('.topbar-left').getByRole('button',{name:'返回',exact:true}).click();
    await detail.waitFor();
    await detail.getByRole('button',{name:'返回图录'}).click();
    assert.equal(await workSearch.inputValue(),'灯市夜行');
    const nav = mobile ? page.locator('.mobile-bottom-nav') : page.locator('.nav-list');
    await nav.getByRole('button',{name:/书架/}).click();
    await page.locator('.shelf-card').first().click();
    await page.getByRole('dialog',{name:'灯市夜行'}).waitFor();
    await page.getByRole('button',{name:'关闭作品详情'}).click();
    assert.deepEqual(errors,[]);
    console.log(`PASS ${width}×${height}: 80 works, paging, search, detail, volume, reading, back, shelf`);
    await ctx.close();
  }
} finally { await browser.close(); }
