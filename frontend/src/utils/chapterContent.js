// 章节正文请求封装（超时覆盖响应体解码全过程，兼容 rel_path、prev_chapter_tail 与 pending_draft）

export async function requestChapterJson(request, path) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const res = await request(path, { signal: controller.signal });
    if (!res.ok) throw new Error(`章节请求失败（HTTP ${res.status}），请重试`);
    return await res.json();
  } catch (error) {
    if (controller.signal.aborted) throw new Error("章节加载超时，请重试");
    if (error instanceof TypeError) throw new Error("章节加载失败，请检查网络后重试");
    if (error instanceof SyntaxError) throw new Error("章节数据异常，请重试");
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export async function requestChapter(request, bookId, chapterKey) {
  const encodedBook = encodeURIComponent(bookId);
  const encodedKey = encodeURIComponent(chapterKey);
  const data = await requestChapterJson(
    request,
    `/chapter?book=${encodedBook}&rel_path=${encodedKey}&file=${encodedKey}`
  );
  if (data?.ok === false || typeof data?.content !== "string") {
    throw new Error("章节数据异常，请重试");
  }
  return {
    content: data.content,
    audit: data.audit ?? null,
    relPath: data.rel_path || chapterKey,
    filename: data.filename || chapterKey.split("/").pop() || chapterKey,
    volume: data.volume || "",
    title: data.title || "",
    wordCount: Number(data.word_count) || 0,
    prevChapterTail: typeof data.prev_chapter_tail === "string" ? data.prev_chapter_tail : "",
    pendingDraft: data.pending_draft ?? null
  };
}
