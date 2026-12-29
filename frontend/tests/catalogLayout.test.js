import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { existsSync, realpathSync } from 'node:fs';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { build } from 'vite';
import vuePlugin from '@vitejs/plugin-vue';

// Real CSS layout, native dialog focus and a reader round trip. Only synthetic
// data is mounted. No app server, login, browser account or CDP port is used.
const browser = [process.env.CHROME_BIN, '/usr/bin/chromium', '/usr/bin/google-chrome',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ...['ProgramFiles', 'ProgramFiles(x86)'].filter((k) => process.env[k]).flatMap((k) =>
    ['Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'].map((suffix) => join(process.env[k], suffix)))
].find((path) => path && existsSync(path));

async function exercise({ createApp, h, ref, nextTick, HomeView }) {
  const check = (ok, msg) => { if (!ok) throw Error(msg); };
  const $ = (selector) => document.querySelector(selector);
  const all = (selector) => [...document.querySelectorAll(selector)];
  const button = (text) => all('button').find((b) => b.textContent.trim() === text);
  async function click(el) { check(el && !el.disabled, 'missing/disabled button'); el.click(); await nextTick(); }
  async function type(el, value) { el.value = value; el.dispatchEvent(new Event('input')); await nextTick(); }
  const longTitle = '一段很长的漫画书名'.repeat(6);
  const rows = Array.from({ length: 80 }, (_, i) => ({
    series_id: `work-${i}`, title: longTitle, author: `佚名${i}`, tags: ['墨绘'],
    volumes: [{ title: '渡桥', volume_number: 1, completed_pages: 8 }], last_read_at: 10, last_read_volume: 1, last_read_page: 5
  }));
  const reader = ref(null);
  createApp({ render: () => reader.value
    ? h('button', { onClick: () => { reader.value = null; } }, '退出阅读')
    : h(HomeView, { seriesList: rows, onOpenReader: (dest) => { reader.value = dest; } })
  }).mount('#app');
  const host = $('.home-view');
  const grid = $('.work-grid');
  const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
  check(innerWidth <= 700 ? columns === 2 : columns >= 3, `wrong number of columns: ${columns}`);
  check(host.scrollWidth <= host.clientWidth, 'catalogue overflow');
  check(all('.work-card').length === 24 && $('.work-card .cloth-name').getBoundingClientRect().height > 0, 'page size or missing-cover fallback');
  await type($('.catalog-head input'), '不存在');
  await click(button('查看全部作品'));
  check(all('.work-card').length === 24 && !$('.catalog-head input').value, 'clear global search');
  await type($('.catalog-head input'), '墨绘');
  await click(button('下一页'));
  const id = 'work-26';
  const card = () => $(`[data-series-id="${id}"]`);
  host.scrollTop = 190;
  const offset = host.scrollTop;
  card().focus({ preventScroll: true });
  await click(card());
  const dialog = $('dialog:modal');
  check(dialog && dialog.contains(document.activeElement), 'modal focus');
  check(dialog.scrollWidth <= dialog.clientWidth && dialog.getBoundingClientRect().width <= innerWidth, 'detail overflow');
  for (const el of [button('返回图录'), button('继续阅读'), $('.detail-body input').parentElement]) {
    check(el.getBoundingClientRect().height >= 44, 'small touch target');
  }
  await type($('.directory input'), '不匹配');
  await click(button('查看全部卷目'));
  check(!$('.directory input').value && $('.volume-row'), 'clear volume search');
  await type($('.directory input'), '第 1 卷');
  await click(button('继续阅读'));
  check(reader.value.seriesId === id && reader.value.pageNumber === 5, 'incorrect resume target');
  await click(button('退出阅读'));
  check($('dialog:modal') && $('.directory input').value === '第 1 卷', 'reader return');
  $('dialog').dispatchEvent(new Event('cancel', { cancelable: true })); // Android's native back bridge
  await nextTick();
  check(!$('dialog').open && $('.catalog-head input').value === '墨绘', 'lost query on back');
  check($('.work-card').dataset.seriesId === 'work-24' && document.activeElement === card(), 'lost page or opener on back');
  check(Math.abs($('.home-view').scrollTop - offset) < 2, 'lost catalogue scroll on back');
}

const skip = !browser ? 'Set CHROME_BIN to run the native browser checks' : process.getuid?.() === 0 ? 'Run Chromium as a non-root user with its sandbox enabled' : false;

test('catalogue and detail at phone, tablet and desktop widths', { skip }, async () => {
  const dir = await mkdtemp(join(tmpdir(), 'manga-catalog-test-'));
  try {
    const entry = 'virtual:catalog-test';
    const sources = `import { createApp, h, ref, nextTick } from 'vue';
      import HomeView from '/src/components/HomeView.vue'; import '/src/style.css'; import '/src/dialogs.css';
      (${exercise.toString()})({createApp,h,ref,nextTick,HomeView}).then(() => parent.postMessage('pass','*'), e => parent.postMessage(e.message,'*'));`;
    const bundle = await build({
      configFile: false, publicDir: false, root: realpathSync.native(fileURLToPath(new URL('../', import.meta.url))), logLevel: 'silent',
      plugins: [vuePlugin(), { name: 'catalog-test', resolveId: (id) => id === entry ? `\0${entry}` : null, load: (id) => id === `\0${entry}` ? sources : null }],
      build: { write: false, cssCodeSplit: false, rollupOptions: { input: entry, output: { format: 'iife', name: 'CatalogTest' } } }
    });
    const { output } = Array.isArray(bundle) ? bundle[0] : bundle;
    const js = output.find((o) => o.isEntry).code;
    const css = output.find((o) => o.fileName.endsWith('.css')).source;
    await writeFile(join(dir, 'fixture.html'), `<!doctype html><meta charset="utf-8"><style>${css}</style><div id="app"></div><script>${js.replace(/<\/script/gi, '<\\/script')}</script>`);
    const widths = [320, 390, 768, 1280];
    await writeFile(join(dir, 'widths.html'), `<!doctype html><meta charset="utf-8"><body><div id="results"></div><script>
      const widths = ${JSON.stringify(widths)}; let frame;
      function next() { if (!widths.length) return; frame = document.createElement('iframe'); frame.width = widths.shift(); frame.height = 760; frame.src = './fixture.html'; document.body.append(frame); }
      onmessage = e => { if (e.source !== frame.contentWindow) return; const p = document.createElement('p'); p.textContent = frame.width + ': ' + e.data; document.querySelector('#results').append(p); frame.remove(); next(); }; next();
    </script>`);
    const { stdout } = await promisify(execFile)(browser, [
      '--headless', '--disable-gpu', '--disable-background-networking', '--no-first-run', '--no-default-browser-check',
      `--user-data-dir=${join(dir, 'profile')}`, '--virtual-time-budget=6000', '--dump-dom', pathToFileURL(join(dir, 'widths.html')).href
    ], { timeout: 30000, maxBuffer: 2 * 1024 * 1024 });
    const results = [...stdout.matchAll(/<p>(.*?)<\/p>/g)].map((m) => m[1]);
    assert.deepEqual(results, widths.map((w) => `${w}: pass`));
  } finally { await rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }); }
});
