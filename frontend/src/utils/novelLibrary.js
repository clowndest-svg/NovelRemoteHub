// 纯小说领域工具：NFKC 检索/排序/置顶、章节标识统一、字数统计、规范排版、行级 Diff、三平台校验

export function normalizeSearchText(value) {
  return String(value ?? "").normalize("NFKC").trim().toLowerCase();
}

/** 统一获取作品唯一 ID */
export function getBookId(book) {
  return String(book?.book_id || book?.id || book?.title || "");
}

/** 统一获取章节跨卷唯一标识（优先 rel_path，兼容旧 filename） */
export function getChapterKey(chapter) {
  if (!chapter) return "";
  if (typeof chapter === "string") return chapter;
  return String(chapter.rel_path || chapter.chapter_file || chapter.filename || "");
}

/** 统一章节展示标题 */
export function formatChapterTitle(chapter) {
  if (!chapter) return "—";
  if (typeof chapter === "string") return chapter.replace(/\.md$/i, "").replace(/_/g, " ");
  if (chapter.title && String(chapter.title).trim()) return String(chapter.title).trim();
  const base = (chapter.chapter_file || chapter.filename || chapter.rel_path || "").split("/").pop() || "";
  return base.replace(/\.md$/i, "").replace(/_/g, " ") || "未命名章节";
}

export function novelTypeLabel(type) {
  return (
    {
      million_long: "百万长篇",
      mid_short: "中短篇精品",
      short_story: "短篇故事"
    }[type] || "连载作品"
  );
}

export function parseTags(genre, tags) {
  if (Array.isArray(tags) && tags.length) {
    return tags.map((t) => String(t).trim()).filter(Boolean).slice(0, 4);
  }
  return String(genre || "")
    .split(/[/·、,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 3);
}

export function formatWordCount(words) {
  const n = Number(words);
  if (!Number.isFinite(n) || n <= 0) return "0 字";
  if (n >= 10000) return `${(n / 10000).toFixed(1)} 万字`;
  return `${Math.round(n)} 字`;
}

export function formatRelativeTime(ts) {
  const sec = Number(ts);
  if (!Number.isFinite(sec) || sec <= 0) return "—";
  const ms = sec > 1e12 ? sec : sec * 1000;
  const diff = Math.max(0, Date.now() - ms);
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  const d = new Date(ms);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** 从单本书对象计算标准化的阅读续读信息 */
export function resolveBookReading(book) {
  if (!book) return null;
  const bookId = getBookId(book);
  if (!bookId || Number(book.chapter_count || 0) <= 0) return null;
  const relPath = String(book.last_read_rel_path || book.last_read_chapter || "").trim();
  if (!relPath) {
    return {
      resume: false,
      at: 0,
      relPath: "",
      title: "",
      percent: 0,
      position: "从首章起读",
      target: { bookId, relPath: "" }
    };
  }
  const progressMap = book.chapter_progress_map || {};
  const entry = progressMap[relPath] || progressMap[relPath.split("/").pop()] || null;
  const rawPct = book.last_read_percent ?? entry?.read_percent;
  const hasPct = rawPct != null && rawPct !== "" && Number.isFinite(Number(rawPct)) && Number(rawPct) >= 0 && Number(rawPct) <= 100;
  const percent = hasPct ? Math.round(Number(rawPct)) : null;
  const title =
    book.last_read_chapter_title ||
    book.recent_chapters?.find((c) => getChapterKey(c) === relPath || c.chapter_file === relPath)?.chapter_title ||
    relPath.split("/").pop().replace(/\.md$/i, "").replace(/_/g, " ");
  const at = Number(book.last_read_at || entry?.updated_at || book.last_opened_at) || 0;
  return {
    resume: true,
    at,
    relPath,
    title,
    percent: percent ?? 0,
    position: percent !== null ? `${title} · 章内 ${percent}%` : title,
    target: { bookId, relPath }
  };
}

/** 判断作品是否已完结 */
export function isBookCompleted(book) {
  const status = String(book?.status || book?.serial_status || book?.read_status || "").toLowerCase();
  return status === "completed" || status === "finished" || status === "已完结" || status === "完结";
}

/**
 * 书库合一过滤与排序：
 * - 支持 all / shelf / ongoing / completed 筛选；
 * - 支持 NFKC 多词实时匹配（书名/作者/题材/标签/简介）；
 * - 置顶作品 is_pinned 永远排在最前，同级再按所选排序规则稳定排列。
 */
export function filterAndSortBooks(books, { filter = "all", query = "", sort = "recent_read" } = {}) {
  const list = Array.isArray(books) ? books.filter((b) => b && getBookId(b)) : [];
  const terms = normalizeSearchText(query).split(/\s+/u).filter(Boolean);

  const filtered = list.filter((book) => {
    if (filter === "shelf" && !book.in_bookshelf) return false;
    if (filter === "completed" && !isBookCompleted(book)) return false;
    if (filter === "ongoing" && isBookCompleted(book)) return false;
    if (!terms.length) return true;
    const fields = [
      book.title || getBookId(book),
      book.author || "",
      book.genre || "",
      book.description || "",
      ...[].concat(book.tags || [])
    ].map(normalizeSearchText);
    return terms.every((term) => fields.some((field) => field.includes(term)));
  });

  const tsOf = (book, keys) => {
    for (const k of keys) {
      const n = Number(book?.[k]);
      if (Number.isFinite(n) && n > 0) return n;
    }
    return 0;
  };

  return [...filtered].sort((a, b) => {
    const pinDiff = Number(Boolean(b.is_pinned)) - Number(Boolean(a.is_pinned));
    if (pinDiff !== 0) return pinDiff;

    if (sort === "recent_read") {
      const diff =
        tsOf(b, ["last_read_at", "last_opened_at", "updated_at"]) -
        tsOf(a, ["last_read_at", "last_opened_at", "updated_at"]);
      if (diff !== 0) return diff;
    } else if (sort === "updated") {
      const diff = tsOf(b, ["updated_at", "created_at"]) - tsOf(a, ["updated_at", "created_at"]);
      if (diff !== 0) return diff;
    } else if (sort === "words") {
      const diff = Number(b.word_count || 0) - Number(a.word_count || 0);
      if (diff !== 0) return diff;
    } else if (sort === "title") {
      const cmp = String(a.title || getBookId(a)).localeCompare(String(b.title || getBookId(b)), "zh-Hans-CN");
      if (cmp !== 0) return cmp;
    }

    return String(a.title || getBookId(a)).localeCompare(String(b.title || getBookId(b)), "zh-Hans-CN");
  });
}

/** 选取全库最近一次有真实阅读进度的续读作品 */
export function findLatestResumeBook(books) {
  let best = null;
  let bestReading = null;
  for (const book of books || []) {
    const r = resolveBookReading(book);
    if (!r?.resume) continue;
    if (!bestReading || r.at > bestReading.at) {
      best = book;
      bestReading = r;
    }
  }
  return best ? { book: best, reading: bestReading } : null;
}

/** 计算正文写作核心指标：净字数、段落数、对白占比与预计阅读时长（分钟） */
export function analyzeChapterText(text) {
  const raw = String(text || "");
  const lines = raw
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith("#"));
  const body = lines.join("\n");
  const netChars = body.replace(/[\s\u3000]/g, "").length;
  const paragraphs = lines.length;
  let dialogueChars = 0;
  for (const match of body.matchAll(/[“「]([^”」]+)[”」]/g)) {
    dialogueChars += match[1].replace(/[\s\u3000]/g, "").length;
  }
  const dialogueRatio = netChars > 0 ? Math.round((dialogueChars / netChars) * 1000) / 10 : 0;
  const estReadMinutes = netChars > 0 ? Math.max(0.5, Math.round((netChars / 400) * 10) / 10) : 0;
  return {
    netChars,
    paragraphs,
    dialogueRatio,
    estReadMinutes
  };
}

/** 一键规范排版：保留标题行，正文段首补两全角空格、半角引号与标点转中文全角 */
export function normalizeNovelFormatting(text) {
  const lines = String(text || "").split(/\r?\n/);
  const out = [];
  for (const rawLine of lines) {
    const trimmed = rawLine.replace(/^[\s\u3000]+|[\s\u3000]+$/g, "");
    if (!trimmed) continue;
    if (trimmed.startsWith("#")) {
      out.push(trimmed);
      continue;
    }
    let line = trimmed;
    // 将成对英文双引号依次转换为中文全角引号
    let open = true;
    line = line.replace(/"/g, () => {
      const q = open ? "“" : "”";
      open = !open;
      return q;
    });
    // 常见半角标点转全角（不影响小数点/网址）
    line = line
      .replace(/,/g, "，")
      .replace(/\?/g, "？")
      .replace(/!/g, "！")
      .replace(/;/g, "；")
      .replace(/(?<![a-zA-Z0-9]):/g, "：");
    out.push(`\u3000\u3000${line}`);
  }
  return out.join("\n\n");
}

/**
 * 轻量行级 Diff（LCS，用于历史版本回退与未合入 AI 草稿左右对照）。
 * 返回左右对齐的行项数组：type 为 'same' | 'del' | 'add' | 'mod'。
 */
export function computeLineDiff(leftText, rightText) {
  const a = String(leftText ?? "").split(/\r?\n/);
  const b = String(rightText ?? "").split(/\r?\n/);
  // 超大文本回退为分段逐行比对，防止 O(N*M) 内存暴涨
  if (a.length * b.length > 250000) {
    const maxLen = Math.max(a.length, b.length);
    const rows = [];
    for (let i = 0; i < maxLen; i++) {
      const l = a[i];
      const r = b[i];
      if (l === r) rows.push({ type: "same", left: l ?? "", right: r ?? "", leftNo: i + 1, rightNo: i + 1 });
      else rows.push({ type: "mod", left: l ?? "", right: r ?? "", leftNo: l !== undefined ? i + 1 : null, rightNo: r !== undefined ? i + 1 : null });
    }
    return rows;
  }

  const m = a.length;
  const n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (a[i] === b[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
      else dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
    }
  }

  const rows = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      rows.push({ type: "same", left: a[i], right: b[j], leftNo: i + 1, rightNo: j + 1 });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      rows.push({ type: "del", left: a[i], right: "", leftNo: i + 1, rightNo: null });
      i++;
    } else {
      rows.push({ type: "add", left: "", right: b[j], leftNo: null, rightNo: j + 1 });
      j++;
    }
  }
  while (i < m) {
    rows.push({ type: "del", left: a[i], right: "", leftNo: i + 1, rightNo: null });
    i++;
  }
  while (j < n) {
    rows.push({ type: "add", left: "", right: b[j], leftNo: null, rightNo: j + 1 });
    j++;
  }
  return rows;
}

/**
 * 三平台发书格式化与标题校验：
 * - tomato（番茄）：首行缩进两全角空格、段落空行
 * - qimao（七猫）：严格校验纯章节标题（去“第X章”前缀）≤ 20 字，且不留多余前缀
 * - shuqi（书旗）：紧凑换行排版与纯标题清理
 */
export function formatPlatformPublish(platform, rawTitle, rawContent) {
  const titleClean = String(rawTitle || "").replace(/^#+\s*/, "").trim();
  const pureTitle = titleClean.replace(/^第[零一二三四五六七八九十百千万0-9]+章[\s:：·\-_]*/, "").trim() || titleClean;
  const normalizedBody = normalizeNovelFormatting(rawContent).replace(/^#+\s*[^\n]*\n*/g, "").trim();

  if (platform === "qimao") {
    const pureLen = [...pureTitle].length;
    const warnings = [];
    if (pureLen === 0) warnings.push("七猫要求填写有效章节纯标题");
    if (pureLen > 20) warnings.push(`七猫纯标题已达 ${pureLen} 字，超出 20 字上限，请精简`);
    if (/[【】\[\]#*]/.test(pureTitle)) warnings.push("七猫标题建议去除特殊符号（【】# *）");
    return {
      platform: "qimao",
      label: "七猫小说",
      title: pureTitle,
      pureTitleLength: pureLen,
      titleValid: pureLen > 0 && pureLen <= 20,
      warnings,
      body: normalizedBody
    };
  }

  if (platform === "shuqi") {
    const body = normalizedBody
      .split(/\n{2,}/)
      .map((p) => p.trim())
      .filter(Boolean)
      .join("\n\n");
    return {
      platform: "shuqi",
      label: "书旗小说",
      title: titleClean || pureTitle,
      pureTitleLength: [...pureTitle].length,
      titleValid: Boolean(titleClean || pureTitle),
      warnings: [],
      body
    };
  }

  return {
    platform: "tomato",
    label: "番茄小说",
    title: titleClean || pureTitle,
    pureTitleLength: [...pureTitle].length,
    titleValid: Boolean(titleClean || pureTitle),
    warnings: [],
    body: normalizedBody
  };
}

/** 构造机审高亮片段数组，用于安全渲染 <mark>（杜绝 v-html XSS） */
export function buildHighlightedSegments(text, issues = []) {
  const source = String(text || "");
  if (!source) return [];
  const ranges = [];
  for (let idx = 0; idx < issues.length; idx++) {
    const issue = issues[idx];
    const word = String(issue?.word || issue?.wrong || "").trim();
    const explicitStart = Number.isInteger(issue?.start) && issue.start >= 0 ? issue.start : -1;
    const explicitEnd = Number.isInteger(issue?.end) && issue.end > explicitStart ? issue.end : -1;
    const severity = issue?.severity || issue?.level || (issue?.type === "sensitive" ? "danger" : "warn");

    if (
      explicitStart >= 0 &&
      explicitEnd > explicitStart &&
      explicitEnd <= source.length &&
      (!word || source.slice(explicitStart, explicitEnd) === word)
    ) {
      ranges.push({
        start: explicitStart,
        end: explicitEnd,
        issueIndex: idx,
        level: severity === "error" || severity === "high" ? "danger" : severity,
        word: word || source.slice(explicitStart, explicitEnd),
        suggestion: issue.suggestion || issue.correct || issue.replacement || ""
      });
      continue;
    }

    if (!word || word.length > 40 || /字$|引号|半角|超长/.test(word)) continue;
    let start = Number.isInteger(issue?.pos) && issue.pos >= 0 ? issue.pos : -1;
    if (start >= 0 && source.slice(start, start + word.length) !== word) {
      start = source.indexOf(word);
    }
    if (start < 0) start = source.indexOf(word);
    if (start >= 0) {
      ranges.push({
        start,
        end: start + word.length,
        issueIndex: idx,
        level: severity === "error" || severity === "high" ? "danger" : severity,
        word,
        suggestion: issue.suggestion || issue.correct || issue.replacement || ""
      });
    }
  }
  if (!ranges.length) return [{ text: source, mark: false }];

  ranges.sort((a, b) => a.start - b.start || b.end - a.end);
  const merged = [];
  let cursor = 0;
  for (const r of ranges) {
    if (r.start < cursor) continue;
    if (r.start > cursor) merged.push({ text: source.slice(cursor, r.start), mark: false });
    merged.push({ text: source.slice(r.start, r.end), mark: true, ...r });
    cursor = r.end;
  }
  if (cursor < source.length) merged.push({ text: source.slice(cursor), mark: false });
  return merged;
}

/** 格式化包含书名、七猫短书名、分类、受众、标签、主角、简介的完整剪贴板建档文本 */
export function formatBookArchiveText(synopsis) {
  const s = synopsis && typeof synopsis === "object" ? synopsis : {};
  const tags = Array.isArray(s.tags) ? s.tags.filter(Boolean).join("、") : String(s.tags || "").trim();
  const roles = Array.isArray(s.roles) ? s.roles.filter(Boolean).join("、") : String(s.roles || "").trim();
  const body = String(s.synopsis_condensed || s.synopsis || "").trim() || "暂无简介";
  return [
    `【作品全名】：${s.title || "—"}`,
    `【七猫短书名(≤15字)】：${s.short_title || s.title || "—"}`,
    `【目标读者】：${s.target_reader || "男频"}`,
    `【作品分类】：${s.category || "—"}`,
    `【作品状态】：${s.status || "连载中"}`,
    `【征文活动】：${s.contest || "无"}`,
    `【核心标签】：${tags || "—"}`,
    `【主角名称】：${roles || "主角"}`,
    "",
    "【作品简介（精炼版）】：",
    body
  ].join("\n");
}
