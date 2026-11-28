import assert from 'node:assert/strict';
import test from 'node:test';
import { canUseComicShortcut, comicPosition, createComicProgressQueue, createComicVolumeLoader, visibleComicIndex } from '../src/utils/comicReader.js';

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const json = (data, ok = true) => ({ ok, json: async () => data });
const saved = () => json({ ok: true });
const book = (volume_number, numbers) => ({ volume: { series_id: 'story', volume_number },
  pages: numbers.map(page_number => ({ series_id: 'story', volume_number, page_number })) });
const at = (volume_number, page_number, read_mode = 'cinema') => ({ series_id: 'story', volume_number, page_number, read_mode });
const event = (volume_number, page_number) => ({ series_id: 'story', volume_number, page_number });

function volumes(request, isCurrentSession = () => true) {
  const states = [];
  return { states, ...createComicVolumeLoader({ request, isCurrentSession, onState: s => states.push(s) }) };
}
function progress(respond, isCurrentSession = () => true) {
  const writes = [], events = [], statuses = [];
  const queue = createComicProgressQueue({ isCurrentSession, onSaved: e => events.push(e), onStatus: s => statuses.push(s),
    request: (url, options) => {
      assert.equal(url, '/api/progress');
      assert.equal(options.method, 'POST');
      writes.push(JSON.parse(options.body));
      return respond(options.signal);
    } });
  return { writes, events, statuses, ...queue };
}

test('latest volume wins even when an aborted request finishes decoding later', async () => {
  const oldBody = deferred(), parsing = deferred(), signals = [];
  const loader = volumes((url, { signal }) => {
    signals.push(signal);
    if (url.endsWith('/1')) return { ok: true, json() { parsing.resolve(); return oldBody.promise; } };
    return json(book(2, [3, 8]));
  });
  const old = loader.load('story', 1, 12);
  await parsing.promise;
  await loader.load('story', 2, 8);
  oldBody.resolve(book(1, [12]));
  await old;
  assert.equal(signals[0].aborted, true);
  assert.deepEqual(loader.states.map(s => [s.volume_number, s.status]), [[1, 'loading'], [2, 'loading'], [2, 'ready']]);
  assert.equal(comicPosition(loader.states[1], 0, 'cinema'), null);
  const last = loader.states.at(-1);
  assert.deepEqual(comicPosition(last, last.index, 'webtoon'), at(2, 8, 'webtoon'));
});

test('load failures clear old frames; retry preserves the target and absent targets use an actual page', async () => {
  const responses = [json(book(1, [2])), json({}, false), json(book(2, [5, 13])), json(book(2, [5, 13])), json(book(3, []))];
  const loader = volumes(() => responses.shift());
  await loader.load('story', 1, 2);
  await loader.load('story', 2, 13);
  const failed = loader.states.at(-1);
  assert.equal(failed.status, 'error');
  assert.deepEqual(failed.pages, []);
  assert.equal(comicPosition(failed, 0, 'cinema'), null);
  await loader.load(failed.series_id, failed.volume_number, failed.targetPage);
  assert.deepEqual(comicPosition(loader.states.at(-1), loader.states.at(-1).index, 'cinema'), at(2, 13));
  await loader.load('story', 2, 999);
  assert.deepEqual(comicPosition(loader.states.at(-1), loader.states.at(-1).index, 'cinema'), at(2, 5));
  await loader.load('story', 3);
  assert.equal(loader.states.at(-1).status, 'empty');
  assert.equal(comicPosition(loader.states.at(-1), 0, 'cinema'), null);
});

test('missing series sends no GET, malformed or mismatched pages do not generate a bookmark', async () => {
  const responses = [json({}), json(book(9, [3])), json(book(1, [0])), json({ pages: [{ series_id: 'other', page_number: 1 }] })];
  const loader = volumes(() => responses.shift());
  await loader.load(null, 1);
  assert.equal(loader.states.at(-1).status, 'unavailable');
  assert.equal(responses.length, 4);
  while (responses.length) {
    await loader.load('story', 1);
    assert.equal(loader.states.at(-1).status, 'error');
    assert.equal(comicPosition(loader.states.at(-1), 0, 'cinema'), null);
  }
});

test('temporary network and gateway failures retry once without using cached volume metadata', async () => {
  for (const first of [new TypeError('fetch failed'), {ok: false, status: 503}]) {
    let calls = 0;
    const loader = volumes((_url, options) => {
      assert.equal(options.cache, 'no-store');
      if (++calls > 1) return json(book(1, [2, 8]));
      if (first instanceof Error) throw first;
      return first;
    });
    await loader.load('story', 1, 8);
    assert.equal(calls, 2);
    assert.deepEqual(loader.states.map(s => s.status), ['loading', 'ready']);
    assert.equal(loader.states.at(-1).index, 1);
  }
});

test('a second gateway failure finishes and credential or data errors are never retried', async () => {
  for (const [response, expected, calls] of [
    [{ok:false,status:503}, 'http', 2], [{ok:false,status:401}, 'auth', 1],
    [{ok:false,status:403}, 'forbidden', 1], [{ok:false,status:404}, 'missing', 1],
    [{ok:true,json:async () => { throw new SyntaxError('HTML'); }}, 'invalid', 1]
  ]) {
    let actual = 0;
    const loader = volumes(() => { actual++; return response; });
    await loader.load('story', 1);
    assert.equal(actual, calls);
    assert.equal(loader.states.at(-1).failure, expected);
  }
});

for (const action of ['unmount', 'switch account']) {
  test(`${action} discards a late volume response and a late save acknowledgement`, async () => {
    let valid = true;
    const gate = deferred(), saveBody = deferred(), parsing = deferred();
    const loader = volumes(() => gate.promise, () => valid);
    const queue = progress(() => ({ ok: true, json() { parsing.resolve(); return saveBody.promise; } }), () => valid);
    const load = loader.load('story', 2, 5);
    queue.enqueue(at(1, 2));
    const drained = queue.flush();
    await parsing.promise;
    queue.enqueue(at(1, 10));
    if (action === 'unmount') { queue.dispose(); loader.dispose(); }
    else valid = false;
    gate.resolve(json(book(2, [5])));
    saveBody.resolve({ ok: true });
    await load;
    assert.equal(await drained, false);
    queue.enqueue(at(2, 5));
    assert.equal(await queue.flush(), false);
    assert.deepEqual(loader.states.map(s => s.status), ['loading']);
    assert.deepEqual(queue.events, []);
    assert.deepEqual(queue.writes, [at(1, 2)]);
  });
}

test('writes are serial, coalesced per volume, and finish on the most recently visited volume', async () => {
  const gate = deferred(), started = deferred();
  let first = true;
  const q = progress(() => {
    if (first) { first = false; started.resolve(); return gate.promise; }
    return saved();
  });
  q.enqueue(at(1, 2));
  await started.promise;
  const flushed = q.flush();
  q.enqueue(at(1, 5)); q.enqueue(at(2, 12)); q.enqueue(at(2, 19)); q.enqueue(at(1, 6, 'webtoon'));
  assert.deepEqual(q.writes, [at(1, 2)]);
  assert.deepEqual(q.events, []);
  assert.equal(q.flush(), flushed);
  gate.resolve(saved());
  assert.equal(await flushed, true);
  assert.deepEqual(q.writes, [at(1, 2), at(2, 19), at(1, 6, 'webtoon')]);
  assert.deepEqual(q.events, [event(1, 2), event(2, 19), event(1, 6)]);
  q.enqueue(at(1, 6, 'webtoon'));
  await q.flush();
  assert.equal(q.writes.length, 3);
  q.enqueue(at(1, 6));
  await q.flush();
  assert.equal(q.writes.at(-1).read_mode, 'cinema');
});

for (const [reason, failure] of [
  ['HTTP failure', () => json({ ok: true }, false)],
  ['unconfirmed response', () => json({ ok: false })],
  ['malformed body', () => ({ ok: true, json: async () => { throw new Error('bad JSON'); } })],
  ['network failure', () => { throw new Error('offline'); }]
]) {
  test(`retry after ${reason} confirms only the latest buffered page`, async () => {
    let fail = true;
    const q = progress(() => fail ? failure() : saved());
    q.enqueue(at(4, 5));
    assert.equal(await q.flush(), false);
    assert.deepEqual(q.events, []);
    assert.equal(q.statuses.at(-1), 'unsynced');
    q.enqueue(at(4, 9)); q.enqueue(at(4, 7, 'webtoon'));
    await Promise.resolve();
    assert.deepEqual(q.writes, [at(4, 5)]);
    fail = false;
    assert.equal(await q.flush(), true);
    assert.deepEqual(q.writes, [at(4, 5), at(4, 7, 'webtoon')]);
    assert.deepEqual(q.events, [event(4, 7)]);
    assert.equal(q.statuses.at(-1), 'synced');
  });
}

test('webtoon position follows the frame at the viewport centre, including the last short frame', () => {
  const viewport = { clientHeight: 400, scrollHeight: 1510, scrollTop: 0, getBoundingClientRect: () => ({ top: 20 }) };
  viewport.children = [1000, 1400, 1510].map(bottom => ({ getBoundingClientRect: () => ({ bottom: 20 + bottom - viewport.scrollTop }) }));
  assert.equal(visibleComicIndex(viewport), 0);
  viewport.scrollTop = 700; assert.equal(visibleComicIndex(viewport), 0);
  viewport.scrollTop = 850; assert.equal(visibleComicIndex(viewport), 1);
  viewport.scrollTop = 1110; assert.equal(visibleComicIndex(viewport), 2);
});

test('keyboard shortcuts yield to controls, dialogs, composition and modifiers', () => {
  for (const tag of ['input', 'button', 'textarea', 'select', 'dialog', 'a[href]']) {
    assert.equal(canUseComicShortcut({ target: { closest: selectors => selectors.split(', ').includes(tag) } }), false);
  }
  for (const key of ['isComposing', 'defaultPrevented', 'ctrlKey', 'metaKey', 'altKey', 'shiftKey']) {
    assert.equal(canUseComicShortcut({ [key]: true }), false);
  }
  assert.equal(canUseComicShortcut({ target: { isContentEditable: true } }), false);
  assert.equal(canUseComicShortcut({ target: { closest: () => null } }), true);
});
