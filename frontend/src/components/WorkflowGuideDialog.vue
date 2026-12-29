<template>
  <Teleport to="body">
    <dialog
      ref="dialogRef"
      class="ms-dialog wide"
      aria-label="新书构思与创作全流程 SOP 指南"
      @cancel.prevent="close"
      @click.self="close"
    >
      <div class="ms-dialog-shell">
        <header class="ms-dialog-head">
          <div class="wg-head-title">
            <Compass :size="18" class="wg-head-icon" aria-hidden="true" />
            <h2 class="font-serif-tang">新书构思与创作全流程 SOP 指南</h2>
          </div>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="close">
            <X :size="18" aria-hidden="true" />
          </button>
        </header>

        <div class="wg-tabs-bar" role="tablist" aria-label="作品体量 SOP 切换">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            role="tab"
            class="wg-tab"
            :class="{ active: activeTab === tab.id }"
            :aria-selected="activeTab === tab.id"
            @click="activeTab = tab.id"
          >
            <component :is="tab.icon" :size="15" aria-hidden="true" />
            <span>{{ tab.label }}</span>
          </button>
        </div>

        <div class="ms-dialog-body wg-body">
          <!-- Tab 1: 百万长篇巨制 SOP -->
          <template v-if="activeTab === 'million'">
            <div class="wg-banner wg-banner-gold">
              <div class="wg-banner-title">
                <ShieldCheck :size="16" aria-hidden="true" />
                <span>千章自洽不崩盘四大基石</span>
              </div>
              <ul class="wg-bullets">
                <li><strong>多书沙盒物理隔离</strong>：每本作品独立存放于专属书库目录，<code>00_设定集/</code>、人物账本与 <code>01_正文/</code> 分卷严格隔离，多书切换互不串味。</li>
                <li><strong>金字塔四级叙事记忆</strong>：世界观规则大典 → 动态人物伏笔总账 → 滚动卷宗切片 → 上章末尾钩子，消除千章长篇上下文遗忘。</li>
                <li><strong>写审同步与快照回退</strong>：每章写入自动留存历史快照与备份，核验战力、人物状态与全角排版规范后再回填总账本。</li>
                <li><strong>增量索引与高流畅度</strong>：基于文件指纹增量同步，千章目录自动启用虚拟窗口与分卷懒挂载，桌面与移动端均稳定流畅。</li>
              </ul>
            </div>

            <h3 class="wg-section-heading">标准五步实操流程</h3>
            <div class="wg-steps">
              <article v-for="step in millionSteps" :key="step.badge" class="wg-step">
                <div class="wg-step-head">
                  <span class="wg-step-badge">{{ step.badge }}</span>
                  <strong>{{ step.title }}</strong>
                  <span class="wg-step-tag">{{ step.tag }}</span>
                </div>
                <p class="wg-step-desc">{{ step.desc }}</p>
              </article>
            </div>

            <div class="wg-rule-box">
              <div class="wg-rule-title">
                <CheckCircle2 :size="15" aria-hidden="true" />
                <span>AI 续写「五查铁律」速查表</span>
              </div>
              <ol class="wg-ordered">
                <li><strong>一查承接钩子</strong>：开篇前三句紧密承接上一章断章悬念与矛盾冲突，绝不脱节。</li>
                <li><strong>二查人物状态</strong>：出场角色位置、境界、持物与核心动机须与人物账本严格对齐。</li>
                <li><strong>三查伏笔闭环</strong>：新埋悬念及时入账，旧伏笔按节奏推进或回收，不留死坑。</li>
                <li><strong>四查烟火节奏</strong>：修真与科技演进融入日常冲突与民生细节，杜绝干瘪堆砌设定。</li>
                <li><strong>五查番茄排版</strong>：正文段首全角缩进、中文全角引号 <code>“”</code>、短段落呼吸感与章末钩子。</li>
              </ol>
            </div>
          </template>

          <!-- Tab 2: 中短篇精品连载 SOP -->
          <template v-else-if="activeTab === 'mid'">
            <div class="wg-banner wg-banner-info">
              <div class="wg-banner-title">
                <Zap :size="16" aria-hidden="true" />
                <span>中短篇精品三大黄金法则（5 万~30 万字 · 高完本率矩阵）</span>
              </div>
              <ul class="wg-bullets">
                <li><strong>单主线高密度推进</strong>：砍掉冗余支线，全书锁定单一核心金手指或主线任务，每 30–50 章收束一轮高潮。</li>
                <li><strong>高频情绪反馈</strong>：单章控制 2500–3500 字，每 3 章一次小反转打脸，每 10 章一次阶梯跃升。</li>
                <li><strong>短周期快速完本</strong>：总篇幅控制在 50–150 章，完本后即可快速复制多题材作品矩阵。</li>
              </ul>
            </div>

            <h3 class="wg-section-heading">中短篇四步敏捷创作流程</h3>
            <div class="wg-steps">
              <article v-for="step in midSteps" :key="step.badge" class="wg-step">
                <div class="wg-step-head">
                  <span class="wg-step-badge">{{ step.badge }}</span>
                  <strong>{{ step.title }}</strong>
                  <span class="wg-step-tag">{{ step.tag }}</span>
                </div>
                <p class="wg-step-desc">{{ step.desc }}</p>
              </article>
            </div>

            <div class="wg-rule-box warn">
              <div class="wg-rule-title">
                <AlertTriangle :size="15" aria-hidden="true" />
                <span>中短篇三大避坑铁律</span>
              </div>
              <ol class="wg-ordered">
                <li><strong>绝不随意换地图</strong>：无需多层位面嵌套，围绕单一核心舞台深挖冲突。</li>
                <li><strong>战力不无限膨胀</strong>：开篇即锁定境界或资源上限，后期不引入破坏基础规则的外挂。</li>
                <li><strong>配角不喧宾夺主</strong>：所有配角与反派均直接服务主角主线目标与即时爽点。</li>
              </ol>
            </div>
          </template>

          <!-- Tab 3: 爆款短故事 / 极速反转 SOP -->
          <template v-else>
            <div class="wg-banner wg-banner-accent">
              <div class="wg-banner-title">
                <Flame :size="16" aria-hidden="true" />
                <span>爆款短故事三核动力（1 万~5 万字 · 3~10 章高能反转）</span>
              </div>
              <ul class="wg-bullets">
                <li><strong>黄金 3 秒强 Hook</strong>：前 100 字直甩极致反差或绝境冲突，不铺垫冗长背景。</li>
                <li><strong>情绪过山车节奏</strong>：隐忍蓄力 → 暗中取证 → 雷霆反击 → 反派彻底崩盘。</li>
                <li><strong>三重高能反转</strong>：表层真相 → 幕后操盘者 → 终局终极震撼，余韵绵长。</li>
              </ul>
            </div>

            <h3 class="wg-section-heading">爆款短故事四步成稿法</h3>
            <div class="wg-steps">
              <article v-for="step in shortSteps" :key="step.badge" class="wg-step">
                <div class="wg-step-head">
                  <span class="wg-step-badge">{{ step.badge }}</span>
                  <strong>{{ step.title }}</strong>
                  <span class="wg-step-tag">{{ step.tag }}</span>
                </div>
                <p class="wg-step-desc">{{ step.desc }}</p>
              </article>
            </div>

            <div class="wg-rule-box">
              <div class="wg-rule-title">
                <CheckCircle2 :size="15" aria-hidden="true" />
                <span>短故事五条铁律军规</span>
              </div>
              <ol class="wg-ordered">
                <li><strong>段落不过三行</strong>：移动端阅读重呼吸感，长段拆分为短句交锋。</li>
                <li><strong>对白皆为博弈</strong>：删除寒暄废话，每句对白承担试探、隐瞒或反制功能。</li>
                <li><strong>先抑后扬拉满</strong>：前期矛盾越紧绷，后期反杀释放情绪越强烈。</li>
                <li><strong>证物前置埋线</strong>：反转所依赖的关键物证必须在前文自然埋伏。</li>
                <li><strong>终局余音绕梁</strong>：收尾落于畅快反杀或细思极恐的留白瞬间。</li>
              </ol>
            </div>
          </template>
        </div>

        <footer class="ms-dialog-foot wg-foot">
          <button type="button" class="ms-btn" @click="createWithCurrentTab">
            <Plus :size="15" aria-hidden="true" />
            <span>{{ createButtonLabel }}</span>
          </button>
          <button type="button" class="ms-btn ms-btn-primary" @click="close">已掌握，关闭</button>
        </footer>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { AlertTriangle, CheckCircle2, Compass, Crown, Flame, Plus, ShieldCheck, X, Zap } from "lucide-vue-next";
import { computed, nextTick, ref, watch } from "vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  initialTab: { type: String, default: "million" }
});

const emit = defineEmits(["close", "open-create"]);

const dialogRef = ref(null);
const activeTab = ref("million");

const tabs = [
  { id: "million", label: "百万长篇 SOP（1000+ 章）", icon: Crown },
  { id: "mid", label: "中短篇精品 SOP", icon: Zap },
  { id: "short", label: "爆款短故事 SOP", icon: Flame }
];

const millionSteps = [
  {
    badge: "阶段 1",
    title: "灵感立项与四件套初始化",
    tag: "新建作品",
    desc: "在书库点击「新建作品」，选择「百万字以上长篇连载」，填写书名、题材与核心梗概并勾选「AI 初始化四件套设定」，系统自动在 00_设定集/ 生成世界观、人物阵营、首卷 30 章细纲与伏笔总账本。"
  },
  {
    badge: "阶段 2",
    title: "首章精磨与定调",
    tag: "开篇立骨",
    desc: "进入工作台「AI 创作」，使用单章续写与策略胶囊打磨第 1 章，确认文风、视角与人设无偏差后，再切双栏编辑器微调定调。"
  },
  {
    badge: "阶段 3",
    title: "批量连更与双审入库",
    tag: "规模化连载",
    desc: "基调稳定后可一次派发 5–10 章批量连更。每次写章自动读取上章 800 字钩子与四件套账本，写完即刻校验并更新故事记忆。"
  },
  {
    badge: "阶段 4",
    title: "分卷滚动推演与设定演化",
    tag: "长线不崩",
    desc: "临近卷末时切换至「推演补纲」或「一键补纲」，滚动规划下一卷 30–50 章细纲；在「设定大典」随时扩展新势力并运行全书冲突排查。"
  },
  {
    badge: "阶段 5",
    title: "三平台智审、插图与导出",
    tag: "发书发布",
    desc: "进入「智审发布」一键切换番茄/七猫（校验 20 字纯标题）/书旗格式，按 5 类问题筛选修复或驳回重构，支持生成 1–4 张水墨插图、复制建档档案及全本 ZIP 导出。"
  }
];

const midSteps = [
  {
    badge: "第 1 步",
    title: "核心爽点立项与紧凑大纲",
    tag: "敏捷立项",
    desc: "新建作品时选择「中短篇精品」，在简介写清金手指规则与核心矛盾，AI 自动规划三幕式主线与前 15 章高频冲突卡点。"
  },
  {
    badge: "第 2 步",
    title: "黄金三章直切冲突",
    tag: "开篇破局",
    desc: "跳过冗长世界观介绍，第 1 章直接抛出压迫处境与能力觉醒，第 2–3 章完成首次强力反击与悬念留钩。"
  },
  {
    badge: "第 3 步",
    title: "5–10 章快节奏批量推进",
    tag: "批量连写",
    desc: "在「AI 创作」选择 5 或 10 章批次并搭配「紧凑推进」快捷策略，严格按主线细纲写-审-存闭环。"
  },
  {
    badge: "第 4 步",
    title: "收束高潮与多平台分发",
    tag: "完本变现",
    desc: "全书 80–150 章收官完结后，使用「智审发布」一键复制建档信息与纯净正文，或导出全本 ZIP 多平台同步。"
  }
];

const shortSteps = [
  {
    badge: "第 1 步",
    title: "高能反转脑洞立项",
    tag: "反转立项",
    desc: "新建作品选择「短篇故事」，填入核心反转设想（如双重身份/局中局/先抑后扬），AI 自动生成人物暗面表、证物清单与 3–10 章反转细纲。"
  },
  {
    badge: "第 2 步",
    title: "3–5 章极速连写成稿",
    tag: "极速成稿",
    desc: "采用 2000–3000 字精炼章幅一次性连写 3–5 章，首章强 Hook 抓人，中段加密试探博弈，终章雷霆收网。"
  },
  {
    badge: "第 3 步",
    title: "伏笔与证物逻辑闭环核查",
    tag: "严密审校",
    desc: "在「设定大典」执行全书冲突排查，或在「智审发布」运行机审与驳回重构，确保反转在情理之中、意料之外。"
  },
  {
    badge: "第 4 步",
    title: "短故事全平台一键复制",
    tag: "多维分发",
    desc: "清洗排版后一键复制纯净文本与作者有话说，直接投递短故事频道或改编分镜脚本。"
  }
];

const createButtonLabel = computed(() => {
  if (activeTab.value === "mid") return "按「中短篇精品」新建作品";
  if (activeTab.value === "short") return "按「爆款短故事」新建作品";
  return "按「百万长篇」新建作品";
});

function normalizeTab(tab) {
  if (tab === "mid" || tab === "mid_short") return "mid";
  if (tab === "short" || tab === "short_story") return "short";
  return "million";
}

function close() {
  if (dialogRef.value?.open) dialogRef.value.close();
  emit("close");
}

function createWithCurrentTab() {
  const typeMap = { million: "million_long", mid: "mid_short", short: "short_story" };
  const novelType = typeMap[activeTab.value] || "million_long";
  close();
  emit("open-create", novelType);
}

watch(
  () => [props.open, props.initialTab],
  async ([isOpen, tab]) => {
    if (isOpen) {
      activeTab.value = normalizeTab(tab);
      await nextTick();
      if (dialogRef.value && !dialogRef.value.open) {
        dialogRef.value.showModal();
      }
    } else if (dialogRef.value?.open) {
      dialogRef.value.close();
    }
  },
  { immediate: true }
);
</script>

<style scoped>
.wg-head-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.wg-head-icon {
  color: var(--accent);
  flex-shrink: 0;
}
.wg-tabs-bar {
  flex-shrink: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 20px;
  background: var(--bg-deep);
  border-bottom: 1px solid var(--ink-border);
}
.wg-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  background-image: none;
  color: var(--text-secondary);
  opacity: 1;
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 150ms ease, background-color 150ms ease, color 150ms ease;
}
.wg-tab:hover:not(.active) {
  border-color: var(--gold);
  background: var(--bg-elevated);
  color: var(--text-main);
}
.wg-tab.active,
.wg-tab.active:hover {
  background: var(--accent);
  background-color: #D64B32;
  background-image: none;
  border-color: var(--accent);
  color: #FFFFFF;
  opacity: 1;
  font-weight: 600;
}
.wg-body {
  gap: 16px;
}
.wg-banner {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wg-banner-gold {
  border-color: rgba(184, 134, 45, 0.35);
  background: var(--gold-soft);
}
.wg-banner-info {
  border-color: rgba(30, 100, 155, 0.25);
  background: var(--status-info-bg);
}
.wg-banner-accent {
  border-color: rgba(214, 75, 50, 0.28);
  background: var(--accent-soft);
}
.wg-banner-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 700;
  color: var(--text-main);
}
.wg-bullets,
.wg-ordered {
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-secondary);
}
.wg-bullets code,
.wg-ordered code {
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(31, 27, 22, 0.06);
  font-size: 12px;
}
.wg-section-heading {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--text-main);
}
.wg-steps {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.wg-step {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wg-step-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.wg-step-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.wg-step-head strong {
  font-size: 13.5px;
  color: var(--text-main);
}
.wg-step-tag {
  margin-left: auto;
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.wg-step-desc {
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-secondary);
}
.wg-rule-box {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wg-rule-box.warn {
  border-color: rgba(168, 100, 10, 0.3);
  background: var(--status-warn-bg);
}
.wg-rule-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-main);
}
.wg-foot {
  justify-content: space-between;
}
@media (max-width: 768px) {
  .wg-tabs-bar {
    padding: 10px 14px;
    flex-wrap: wrap;
    gap: 8px;
  }
  .wg-tab {
    min-height: 44px;
    padding: 8px 12px;
    white-space: nowrap;
  }
  .wg-foot {
    flex-direction: column-reverse;
    align-items: stretch;
  }
}
</style>
