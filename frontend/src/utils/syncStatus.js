async function runStep(request, path) {
  try {
    const res = await request(path, { method: "POST" });
    const body = await res.json().catch(() => ({}));
    if (res.ok && body?.ok === true) {
      return { ok: true, busy: false, code: "" };
    }
    return {
      ok: false,
      busy: body?.busy === true,
      code: typeof body?.code === "string" ? body.code : "",
      status: res.status
    };
  } catch {
    return { ok: false, busy: false, code: "", status: 0 };
  }
}

export async function syncWorkspace(request, { cloudWeb, retryCloudOnly = false }) {
  if (!retryCloudOnly) {
    const ws = await runStep(request, "/api/creation/sync");
    if (!ws.ok) {
      const msg = ws.code === "LOCAL_DB_UNAVAILABLE"
        ? "本机数据库暂不可用，工作区同步失败，请稍后重试。"
        : "工作区同步失败，请检查连接后重试。";
      return { retryCloudOnly: false, message: msg };
    }
  }
  if (cloudWeb) return { retryCloudOnly: false, message: "云端作品目录已刷新。" };
  const cloud = await runStep(request, "/api/sync/db-now");
  if (!cloud.ok) {
    const msg = cloud.busy
      ? "工作区已刷新，后台同步正在进行中，云端未同步完成可稍后点同步按钮重试。"
      : cloud.code === "LOCAL_DB_UNAVAILABLE"
      ? "工作区已刷新，但本机数据库暂不可用，云端未同步。可稍后重试。"
      : "工作区已刷新，但云端未同步。可点同步按钮重试云端。";
    return { retryCloudOnly: true, message: msg };
  }
  return { retryCloudOnly: false, message: "工作区、云端动态漫画和数据库均已同步。" };
}
