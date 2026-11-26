// Keep the deadline active through body decoding, not just response headers.
export async function requestChapterJson(request, path) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const res = await request(path, { signal: controller.signal });
    if (!res.ok) throw new Error(`章节请求失败（HTTP ${res.status}），请重试`);
    return await res.json();
  } catch (error) {
    if (controller.signal.aborted) throw new Error('章节加载超时，请重试');
    if (error instanceof TypeError) throw new Error('章节加载失败，请检查网络后重试');
    if (error instanceof SyntaxError) throw new Error('章节数据异常，请重试');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export async function requestChapter(request, bookId, filename) {
  const data = await requestChapterJson(request,
    `/chapter?book=${encodeURIComponent(bookId)}&file=${encodeURIComponent(filename)}`);
  if (data?.ok === false || typeof data?.content !== 'string') throw new Error('章节数据异常，请重试');
  return { content: data.content, audit: data.audit ?? null };
}
