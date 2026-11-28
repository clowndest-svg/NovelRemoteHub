async function runStep(request, path) {
  try {
    const res = await request(path, { method: "POST" });
    return res.ok && (await res.json()).ok === true;
  } catch {
    return false;
  }
}

export async function syncWorkspace(request, { cloudWeb, retryCloudOnly = false }) {
  if (!retryCloudOnly && !await runStep(request, "/api/creation/sync")) {
    return { retryCloudOnly: false, message: "工作区同步失败，请检查连接后重试。" };
  }
  if (cloudWeb) return { retryCloudOnly: false, message: "云端作品目录已刷新。" };
  if (!await runStep(request, "/api/sync/db-now")) {
    return { retryCloudOnly: true, message: "工作区已刷新，但云端未同步。可点同步按钮重试云端。" };
  }
  return { retryCloudOnly: false, message: "工作区、云端动态漫画和数据库均已同步。" };
}
