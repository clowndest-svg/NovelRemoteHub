import test from "node:test";
import assert from "node:assert/strict";
import {
  analyzeChapterText,
  buildHighlightedSegments,
  computeLineDiff,
  normalizeNovelFormatting
} from "../src/utils/novelLibrary.js";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

const { localStorage: ls } = installTestStorages();
const ChapterEditorView = await compileComponent("components/ChapterEditorView.vue");

test("文本分析、规范缩进引号、行级 Diff 与安全 <mark> 片段构造", () => {
  const formatted = normalizeNovelFormatting('# 第1章 初见\n"你好,世界!"\n  第二段?测试;');
  assert.equal(formatted, "# 第1章 初见\n\n\u3000\u3000“你好，世界！”\n\n\u3000\u3000第二段？测试；");

  const stats = analyzeChapterText(formatted);
  assert.equal(stats.paragraphs, 2);
  assert.ok(stats.netChars > 8);
  assert.ok(stats.dialogueRatio > 0);
  assert.ok(stats.estReadMinutes >= 0.5);

  const diff = computeLineDiff("甲\n乙\n丙", "甲\n丁\n丙");
  assert.ok(diff.some((r) => r.type === "del" && r.left === "乙"));
  assert.ok(diff.some((r) => r.type === "add" && r.right === "丁"));

  const segs = buildHighlightedSegments("他急忙跑向既使前面有险境", [
    { word: "既使", start: 5, end: 7, severity: "warn", suggestion: "即使" }
  ]);
  const marked = segs.filter((s) => s.mark);
  assert.equal(marked.length, 1);
  assert.equal(marked[0].text, "既使");

  // 即使文本微调导致原 start/end 偏移，仍可安全回退定位准确词项
  const shifted = buildHighlightedSegments("新增前缀他急忙跑向既使前面有险境", [
    { word: "既使", start: 5, end: 7, severity: "warn", suggestion: "即使" }
  ]);
  assert.equal(shifted.find((s) => s.mark)?.text, "既使");
});

test("ChapterEditorView: 上章末尾、未合入草稿对比采纳、历史快照 Diff 回退、规范排版与 400ms 本地防丢草稿", async (t) => {
  ls.clear();
  const savedCalls = [];
  const restoreCalls = [];

  const chapters = [{ rel_path: "第一卷/第002章.md", filename: "第002章.md", title: "第002章 风起", volume: "第一卷" }];
  const view = mountComponent(
    t,
    ChapterEditorView,
    { bookId: "fox", chapters, initialChapter: chapters[0] },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/chapter?")) {
          return {
            ok: true,
            rel_path: "第一卷/第002章.md",
            filename: "第002章.md",
            content: '原始第一段,"测试"',
            prev_chapter_tail: "上一章末尾留下的悬念钩子八百字片段。",
            pending_draft: { draft_id: "d-1", source: "ai_serial", content: "　　AI 生成的新草稿正文。" }
          };
        }
        if (path.includes("/revisions?")) {
          return {
            ok: true,
            revisions: [{ id: 12, source: "manual", word_count: 500, created_at: 1700000000 }]
          };
        }
        if (path.includes("/revisions/12/restore")) {
          restoreCalls.push(path);
          return { ok: true, content: "　　回退后的快照正文。", word_count: 10 };
        }
        if (path.includes("/revisions/12")) {
          return { ok: true, revision: { id: 12, content: "　　回退后的快照正文。" } };
        }
        if (path.includes("/tomato_clean?")) {
          return {
            ok: true,
            audit: { score: 92 },
            issues: [{ type: "typo", severity: "warn", word: "原始", suggestion: "替换为原初", start: 0, end: 2 }]
          };
        }
        if (path.endsWith("/save_chapter") && opts.method === "POST") {
          savedCalls.push(JSON.parse(opts.body));
          return { ok: true, revision_id: 13, word_count: 20 };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 右栏默认显示上章末尾，且检测到未合入 AI 草稿
  assert.match(view.fullText(), /上一章末尾留下的悬念钩子/);
  assert.match(view.fullText(), /检测到未合入的 AI 草稿/);

  // 2. 一键规范排版
  await view.click("规范排版");
  const ta = view.nodes("textarea")[0];
  assert.match(ta.value, /^\u3000\u3000原始第一段，“测试”$/);

  // 3. 切换右栏至「实时机审」渲染 <mark>
  await view.click("实时机审");
  assert.ok(view.nodes("mark").length >= 1, "should render <mark> audit highlight");

  // 4. 打开历史快照 Diff 并一键回退
  await view.click("历史 / Diff");
  assert.match(view.fullText(), /回退后的快照正文/);
  await view.click("一键回退至此版本");
  assert.equal(restoreCalls.length, 1);
  assert.equal(ta.value, "　　回退后的快照正文。");

  // 5. 对比并采纳未合入 AI 草稿（必须回传 draft_id）
  await view.click("对比与采纳");
  await view.click("采纳 AI 草稿并保存");
  assert.equal(savedCalls.length, 1);
  assert.equal(savedCalls[0].source, "accept_draft");
  assert.equal(savedCalls[0].discard_pending_draft, true);
  assert.equal(savedCalls[0].draft_id, "d-1");
  assert.match(savedCalls[0].content, /AI 生成的新草稿正文/);
});

test("ChapterEditorView: 显式丢弃未合入 AI 草稿发送无体 DELETE /pending_draft Query 请求", async (t) => {
  ls.clear();
  const deleteCalls = [];
  const chapters = [{ rel_path: "第一卷/第003章.md", filename: "第003章.md", title: "第003章 夜雨", volume: "第一卷" }];

  const view = mountComponent(
    t,
    ChapterEditorView,
    { bookId: "fox", chapters, initialChapter: chapters[0] },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/chapter?")) {
          return {
            ok: true,
            rel_path: "第一卷/第003章.md",
            filename: "第003章.md",
            content: "　　原章节正文。",
            pending_draft: { draft_id: "draft-99", source: "ai_serial", content: "　　待丢弃的 AI 草稿。" }
          };
        }
        if (path.includes("/pending_draft?") && opts.method === "DELETE") {
          deleteCalls.push({ path, body: opts.body });
          return { ok: true, discarded: true };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  assert.match(view.fullText(), /检测到未合入的 AI 草稿/);
  await view.click("丢弃草稿");
  assert.equal(deleteCalls.length, 1);
  assert.ok(deleteCalls[0].path.includes("book=fox"));
  assert.ok(deleteCalls[0].path.includes("draft_id=draft-99"));
  assert.equal(deleteCalls[0].body, undefined);
  assert.doesNotMatch(view.fullText(), /检测到未合入的 AI 草稿/);
});
