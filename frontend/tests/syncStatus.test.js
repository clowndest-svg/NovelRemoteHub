import test from 'node:test';
import assert from 'node:assert/strict';
import { syncWorkspace } from '../src/utils/syncStatus.js';

function scripted(...responses) {
  const paths = [];
  return { paths, request: async (path) => {
    paths.push(path);
    const r = responses.shift();
    if (r instanceof Error) throw r;
    return { ok: r[0], json: async () => ({ ok: r[1] }) };
  }};
}
for (const [label, response] of [['断网', new Error()], ['HTTP 500', [false, true]], ['业务失败', [true, false]]]) {
  test(`工作区${label}不误报或继续云同步`, async () => {
    const { request, paths } = scripted(response);
    assert.match((await syncWorkspace(request, {cloudWeb: false})).message, /工作区同步失败/);
    assert.deepEqual(paths, ['/api/creation/sync']);
  });
}
test('部分失败可以只重试云端', async () => {
  const { request, paths } = scripted([true,true], [true,false], [true,true]);
  const first = await syncWorkspace(request, {cloudWeb: false});
  assert.equal(first.retryCloudOnly, true);
  assert.match(first.message, /云端未同步/);
  const retry = await syncWorkspace(request, {cloudWeb: false, retryCloudOnly: true});
  assert.equal(retry.retryCloudOnly, false);
  assert.match(retry.message, /均已同步/);
  assert.deepEqual(paths, ['/api/creation/sync', '/api/sync/db-now', '/api/sync/db-now']);
});
test('云端站点只刷新作品目录', async () => {
  const { request, paths } = scripted([true,true]);
  assert.match((await syncWorkspace(request, {cloudWeb: true})).message, /目录已刷新/);
  assert.deepEqual(paths, ['/api/creation/sync']);
});

test('同步接口返回 busy:true 或 503 LOCAL_DB_UNAVAILABLE 时给出精确提示', async () => {
  let step = 0;
  const busyRes = await syncWorkspace(async () => {
    step++;
    if (step === 1) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    return { ok: true, status: 200, json: async () => ({ ok: false, busy: true }) };
  }, { cloudWeb: false });
  assert.equal(busyRes.retryCloudOnly, true);
  assert.match(busyRes.message, /正在进行中/);

  const dbUnavailable = await syncWorkspace(async () => ({
    ok: false,
    status: 503,
    json: async () => ({ ok: false, code: 'LOCAL_DB_UNAVAILABLE' })
  }), { cloudWeb: false });
  assert.equal(dbUnavailable.retryCloudOnly, false);
  assert.match(dbUnavailable.message, /数据库暂不可用/);
});
