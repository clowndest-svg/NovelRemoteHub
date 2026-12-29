"""番茄 / 七猫 / 书旗三平台清洗、全维度机审、<mark> 缺陷定位、一键纠错、ZIP 导出与油猴模板渲染。"""
import datetime
import hashlib
import hmac
import html
import io
import json
import os
import re
import sys
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from backend.novel import illustrations
from backend.novel import manager as novel_manager
from backend.novel.storage import safe_component

# 高危风控违禁词（可能导致封书或人工复审直接驳回）
SENSITIVE_RED: list[str] = [
    "文革",
    "六四",
    "暴动",
    "迷药",
    "黄色小说",
    "邪教",
    "国家领导人",
    "冰毒",
    "海洛因",
    "大麻",
    "反党",
    "颠覆政权",
    "偷渡",
    "器官买卖",
    "法轮功",
    "肉便器",
    "轮奸",
    "幼女",
    "强奸犯",
    "自杀指南",
]

# 低俗与违规警告词（可能触发降权或限制推荐）
SENSITIVE_YELLOW: list[str] = [
    "操你妈",
    "傻逼",
    "狗日",
    "婊子",
    "贱人",
    "做爱",
    "打炮",
    "裸体",
    "内裤",
    "胸部",
    "下体",
    "阴茎",
    "自慰",
    "性交",
    "春药",
    "催情",
    "开房",
    "包养",
    "援交",
    "嫖娼",
]

# 常见网文错别字与语病易混词典（错词 -> 建议正确词）
TYPOS_DICTIONARY: dict[str, str] = {
    "在次": "再次",
    "在度": "再度",
    "在见": "再见",
    "在接在厉": "再接再厉",
    "再接再励": "再接再厉",
    "迫不急待": "迫不及待",
    "按步就班": "按部就班",
    "按排": "安排",
    "必竞": "毕竟",
    "针炙": "针灸",
    "幅员广阔": "幅员辽阔",
    "幅员辽宽": "幅员辽阔",
    "默守成规": "墨守成规",
    "走头无路": "走投无路",
    "名信片": "明信片",
    "水笼头": "水龙头",
    "做战": "作战",
    "做品": "作品",
    "即然如此": "既然如此",
    "即然": "既然",
    "既使": "即使",
    "订制": "定制",
    "以候": "以后",
    "时后": "时候",
    "登录帐号": "登录账号",
    "帐号": "账号",
    "相形见拙": "相形见绌",
    "鬼鬼崇崇": "鬼鬼祟祟",
    "滥芋充数": "滥竽充数",
    "脉博": "脉搏",
    "原形必露": "原形毕露",
    "穿流不息": "川流不息",
    "大相径廷": "大相径庭",
    "名列前矛": "名列前茅",
    "变本加利": "变本加厉",
    "趋之若骛": "趋之若鹜",
    "一愁莫展": "一筹莫展",
    "重蹈复辙": "重蹈覆辙",
    "精兵减政": "精兵简政",
    "出奇致胜": "出奇制胜",
    "甘败下风": "甘拜下风",
    "叹为观之": "叹为观止",
    "帐单": "账单",
    "金榜提名": "金榜题名",
    "名符其实": "名副其实",
    "融汇贯通": "融会贯通",
    "声名雀起": "声名鹊起",
    "唯妙唯肖": "惟妙惟肖",
    "首当其充": "首当其冲",
    "心无旁鹜": "心无旁骛",
    "巧夺天功": "巧夺天工",
    "不径而走": "不胫而走",
    "如法泡制": "如法炮制",
    "翻天复地": "翻天覆地",
    "世外桃园": "世外桃源",
    "言简意骇": "言简意赅",
    "纷至踏来": "纷至沓来",
    "饮鸠止渴": "饮鸩止渴",
    "杀一敬百": "杀一儆百",
    "莫不关心": "漠不关心",
    "蜂涌而至": "蜂拥而至",
    "提心掉胆": "提心吊胆",
    "惹事生非": "惹是生非",
    "坐阵": "坐镇",
    "座落": "坐落",
    "家俱": "家具",
    "按耐不住": "按捺不住",
    "按耐": "按捺",
    "按奈": "按捺",
    "美仑美奂": "美轮美奂",
    "决对不能": "绝对不能",
    "决对": "绝对",
    "震憾": "震撼",
    "精萃": "精粹",
    "寒喧": "寒暄",
    "喧泄": "宣泄",
    "渡假村": "度假村",
    "渡过难关": "度过难关",
    "渡过危机": "度过危机",
    "凑和": "凑合",
    "不记其数": "不计其数",
    "挺而走险": "铤而走险",
    "悬梁刺骨": "悬梁刺股",
    "无微不致": "无微不至",
    "怨天由人": "怨天尤人",
    "仗义直言": "仗义执言",
    "蛛丝蚂迹": "蛛丝马迹",
    "追朔": "追溯",
    "通霄达旦": "通宵达旦",
    "黄梁美梦": "黄粱美梦",
}

# 科幻/修仙专有名词审核保护白名单
SCI_FI_XIANXIA_WHITELIST: set[str] = {
    "狄拉克",
    "狄拉克海",
    "端粒酶",
    "二向箔",
    "自旋",
    "费米子",
    "玻色子",
    "拓扑",
    "离心机",
    "海弗里克",
    "夸克",
    "曲率",
    "中子星",
    "强相互作用",
    "微波等离子",
    "化学气相沉积",
    "真空腔体",
    "太上量子",
    "混元造化",
    "始皇帝",
    "炼气",
    "筑基",
    "金丹",
    "元婴",
    "化神",
    "量子纠缠",
    "高能粒子",
    "电磁力",
    "弱相互作用",
    "光速飞船",
    "引力波",
    "超导",
    "核聚变",
    "反物质",
    "暗能量",
    "暗物质",
}

_SENSITIVE_RED_RE = re.compile("|".join(re.escape(w) for w in sorted(SENSITIVE_RED, key=len, reverse=True)))
_SENSITIVE_YELLOW_RE = re.compile("|".join(re.escape(w) for w in sorted(SENSITIVE_YELLOW, key=len, reverse=True)))
_TYPOS_RE = re.compile("|".join(re.escape(w) for w in sorted(TYPOS_DICTIONARY.keys(), key=len, reverse=True)))

QIMAO_MAX_PURE_TITLE_LEN = 20
PUBLISH_RO_PURPOSE = "fanqie-publish-ro-v1"


def extract_pure_title(full_title: str) -> str:
    """去除“第XXX章”前缀，提取纯章节标题（供番茄与七猫标题框使用）。"""
    title = str(full_title or "").strip()
    match = re.match(r"^第\s*\d+\s*章[\s_：:\-—]*(.*)", title)
    if match and match.group(1).strip():
        return match.group(1).strip()
    return title


def auto_fix_tomato_content(
    content: str,
    *,
    wrong_word: Optional[str] = None,
    correct_word: Optional[str] = None,
) -> dict[str, Any]:
    """一键修复全部错别字与标点，或按 wrong_word/correct_word 执行定点词汇替换。"""
    if wrong_word is not None:
        if not isinstance(wrong_word, str) or not wrong_word or len(wrong_word) > 200:
            raise ValueError("待替换词格式或长度无效")
        if not isinstance(correct_word, str) or len(correct_word) > 200:
            raise ValueError("替换目标词格式或长度无效")
        count = content.count(wrong_word)
        return {
            "fixed_content": content.replace(wrong_word, correct_word),
            "replaced_count": count,
        }

    fixed = content
    replaced_count = 0

    def _replace_typo(match: re.Match[str]) -> str:
        nonlocal replaced_count
        replaced_count += 1
        return TYPOS_DICTIONARY[match.group(0)]

    fixed = _TYPOS_RE.sub(_replace_typo, fixed)

    punct_map = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
    for ep, cp in punct_map.items():
        if ep in fixed:
            replaced_count += fixed.count(ep)
            fixed = fixed.replace(ep, cp)

    fixed = re.sub(r"？{3,}", "？？", fixed)
    fixed = re.sub(r"！{3,}", "！！", fixed)
    return {"fixed_content": fixed, "replaced_count": replaced_count}


def clean_for_tomato(
    markdown_text: str,
    chapter_filename: str = "",
    auto_fix_typos: bool = True,
) -> dict[str, Any]:
    """清洗 Markdown 正文为网文三平台通用发布格式（双全角空格缩进、中文全角标点、规范标题）。"""
    raw_lines = markdown_text.splitlines()
    clean_lines: list[str] = []

    standard_title = ""
    if chapter_filename:
        base = os.path.basename(chapter_filename).replace(".md", "")
        match = re.match(r"(第\d+章)[_：:\s]*(.*)", base)
        if match:
            standard_title = f"{match.group(1)} {match.group(2).strip()}".strip()
        else:
            standard_title = base.replace("_", " ").strip()

    for raw_line in raw_lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# 《") or line.startswith("# "):
            if not standard_title and re.match(r"^#\s*第\d+章", line):
                standard_title = re.sub(r"^[#\s]+", "", line).replace("：", " ").replace(":", " ").replace("_", " ").strip()
            continue
        if line.startswith("## 第一卷") or line.startswith("## "):
            if not standard_title and re.match(r"^##\s*第\d+章", line):
                standard_title = re.sub(r"^[#\s]+", "", line).replace("：", " ").replace(":", " ").replace("_", " ").strip()
            continue
        if line.startswith("### 第"):
            clean_t = re.sub(r"^[#\s]+", "", line).replace("：", " ").replace(":", " ").replace("_", " ").strip()
            if not standard_title:
                standard_title = clean_t
            continue
        if re.match(r"^[-*_]{3,}$", line):
            continue

        text = line
        text = re.sub(r"\*{1,3}(.*?)\*{1,3}", r"\1", text)
        text = re.sub(r"^>\s*", "", text)
        text = re.sub(r"`(.*?)`", r"\1", text)

        parts = text.split('"')
        if len(parts) > 1:
            fixed_text = ""
            for idx, part in enumerate(parts):
                fixed_text += part
                if idx < len(parts) - 1:
                    fixed_text += "“" if idx % 2 == 0 else "”"
            text = fixed_text

        text = text.replace(",", "，").replace("?", "？").replace("!", "！").replace(":", "：").replace(";", "；")
        text = re.sub(r"？{3,}", "？？", text)
        text = re.sub(r"！{3,}", "！！", text)
        text = re.sub(r"(\?|？)(\!|！)", "？！", text)

        text = text.strip()
        if text:
            clean_lines.append("\u3000\u3000" + text)

    clean_content = "\n\n".join(clean_lines)
    replaced_count = 0
    if auto_fix_typos:
        auto_res = auto_fix_tomato_content(clean_content)
        clean_content = auto_res["fixed_content"]
        replaced_count = auto_res["replaced_count"]

    pure_chars = len(clean_content) - clean_content.count("\u3000") - clean_content.count("\n")
    pure_title = extract_pure_title(standard_title)
    return {
        "title": standard_title,
        "pure_title": pure_title,
        "content": clean_content,
        "char_count": pure_chars,
        "word_count": pure_chars,
        "line_count": len(clean_lines),
        "replaced_count": replaced_count,
    }


def _build_marked_html(
    content: str,
    issues: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """按缺陷起止位置生成安全转义后的 `<mark>` 高亮 HTML 及点击跳转定位清单。"""
    spans: list[dict[str, Any]] = []
    for item in issues:
        start = item.get("start")
        end = item.get("end")
        word = item.get("word", "")
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(content) and word:
            spans.append(item)

    # 优先高严重级别，去重叠后按文本偏移正序拼装 HTML
    severity_rank = {"danger": 0, "warn": 1, "info": 2}
    spans.sort(key=lambda x: (x["start"], severity_rank.get(x.get("level", "info"), 2), -(x["end"] - x["start"])))
    non_overlapping: list[dict[str, Any]] = []
    last_end = 0
    for item in spans:
        if item["start"] < last_end:
            continue
        non_overlapping.append(item)
        last_end = item["end"]

    parts: list[str] = []
    mark_positions: list[dict[str, Any]] = []
    cursor = 0
    for idx, item in enumerate(non_overlapping):
        start = item["start"]
        end = item["end"]
        if start > cursor:
            parts.append(html.escape(content[cursor:start]))
        level = item.get("level", "info")
        mark_class = (
            "tomato-mark-red"
            if level == "danger"
            else ("tomato-mark-yellow" if level == "warn" else "tomato-mark-blue")
        )
        matched = content[start:end]
        escaped_word = html.escape(matched, quote=True)
        escaped_msg = html.escape(str(item.get("msg", "")), quote=True)
        parts.append(
            f'<mark class="{mark_class}" data-mark-index="{idx}" data-word="{escaped_word}" '
            f'data-level="{html.escape(level, quote=True)}" data-type="{html.escape(str(item.get("type", "")), quote=True)}" '
            f'title="{escaped_msg}">{html.escape(matched)}</mark>'
        )
        mark_positions.append(
            {
                "index": idx,
                "word": matched,
                "level": level,
                "severity": level,
                "type": item.get("type", ""),
                "msg": item.get("msg", ""),
                "suggestion": item.get("suggestion", ""),
                "replacement": item.get("replacement", ""),
                "start": start,
                "end": end,
                "snippet": item.get("snippet", ""),
            }
        )
        cursor = end
    if cursor < len(content):
        parts.append(html.escape(content[cursor:]))
    return "".join(parts), mark_positions


def _build_platform_checks(full_title: str, char_count: int) -> dict[str, dict[str, Any]]:
    """生成番茄、七猫（含 20 字纯标题校验）、书旗三平台发布规范校验结果。"""
    pure_title = extract_pure_title(full_title)
    pure_len = len(pure_title)
    qimao_title_ok = 0 < pure_len <= QIMAO_MAX_PURE_TITLE_LEN

    fanqie_warnings: list[str] = []
    if char_count < 2000:
        fanqie_warnings.append("番茄单章字数低于 2000 字推荐线")
    if not full_title:
        fanqie_warnings.append("缺少章节标题")

    qimao_warnings: list[str] = []
    if pure_len == 0:
        qimao_warnings.append("七猫纯标题不能为空")
    elif pure_len > QIMAO_MAX_PURE_TITLE_LEN:
        qimao_warnings.append(f"七猫纯标题长度 {pure_len} 字，超出 {QIMAO_MAX_PURE_TITLE_LEN} 字上限")
    if char_count < 2000:
        qimao_warnings.append("七猫单章建议不少于 2000 字")

    shuqi_warnings: list[str] = []
    if not full_title:
        shuqi_warnings.append("书旗完整标题不能为空")
    if char_count < 2000:
        shuqi_warnings.append("书旗单章建议不少于 2000 字")

    return {
        "fanqie": {
            "id": "fanqie",
            "name": "番茄小说",
            "title": full_title,
            "pure_title": pure_title,
            "valid": len(fanqie_warnings) == 0,
            "warnings": fanqie_warnings,
        },
        "qimao": {
            "id": "qimao",
            "name": "七猫作家中心",
            "title": pure_title,
            "pure_title": pure_title,
            "pure_title_len": pure_len,
            "max_title_len": QIMAO_MAX_PURE_TITLE_LEN,
            "title_valid": qimao_title_ok,
            "valid": qimao_title_ok and len(qimao_warnings) == 0,
            "warnings": qimao_warnings,
        },
        "shuqi": {
            "id": "shuqi",
            "name": "书旗作家平台",
            "title": full_title,
            "full_title": full_title,
            "pure_title": pure_title,
            "valid": len(shuqi_warnings) == 0,
            "warnings": shuqi_warnings,
        },
    }


def audit_for_tomato(
    cleaned_result: dict[str, Any],
    *,
    platform: str = "fanqie",
) -> dict[str, Any]:
    """番茄 / 七猫 / 书旗三平台全维度机审预检，输出 `<mark>` 缺陷定位列表与平台规范结论。"""
    char_count = int(cleaned_result["char_count"])
    content = str(cleaned_result["content"])
    title = str(cleaned_result.get("title", ""))
    pure_title = extract_pure_title(title)
    norm_platform = "fanqie" if platform in ("tomato", "fanqie", "") else platform

    issues: list[dict[str, Any]] = []
    typo_hits: list[dict[str, Any]] = []
    sensitive_hits: list[dict[str, Any]] = []
    layout_warnings: list[dict[str, Any]] = []
    penalty = 0

    # 1. 高危敏感词检测
    for match in _SENSITIVE_RED_RE.finditer(content):
        word = match.group(0)
        if word in SCI_FI_XIANXIA_WHITELIST:
            continue
        start = max(0, match.start() - 15)
        end = min(len(content), match.end() + 15)
        snippet = "..." + content[start:end].replace("\n", " ") + "..."
        if any(term in snippet for term in SCI_FI_XIANXIA_WHITELIST if word in term):
            continue
        entry = {
            "type": "sensitive_red",
            "category": "danger",
            "category_name": "高危风控",
            "level": "danger",
            "severity": "danger",
            "word": word,
            "msg": f"命中高危涉敏/风控词「{word}」，平台机审极易直接驳回",
            "suggestion": "建议避讳、使用代指或完全删除",
            "snippet": snippet,
            "context": snippet,
            "pos": match.start(),
            "start": match.start(),
            "end": match.end(),
        }
        issues.append(entry)
        sensitive_hits.append(entry)
        penalty += 15

    # 2. 低俗警告词检测
    for match in _SENSITIVE_YELLOW_RE.finditer(content):
        word = match.group(0)
        if word in SCI_FI_XIANXIA_WHITELIST:
            continue
        start = max(0, match.start() - 15)
        end = min(len(content), match.end() + 15)
        snippet = "..." + content[start:end].replace("\n", " ") + "..."
        if any(term in snippet for term in SCI_FI_XIANXIA_WHITELIST if word in term):
            continue
        entry = {
            "type": "sensitive_yellow",
            "category": "warn",
            "category_name": "违规警告",
            "level": "warn",
            "severity": "warn",
            "word": word,
            "msg": f"发现可能触发低俗/粗口限流词汇「{word}」",
            "suggestion": "建议替换为文雅表达，避免推荐池降权",
            "snippet": snippet,
            "context": snippet,
            "pos": match.start(),
            "start": match.start(),
            "end": match.end(),
        }
        issues.append(entry)
        sensitive_hits.append(entry)
        penalty += 5

    # 3. 高频错别字检测
    for match in _TYPOS_RE.finditer(content):
        wrong = match.group(0)
        right = TYPOS_DICTIONARY.get(wrong, "")
        start = max(0, match.start() - 15)
        end = min(len(content), match.end() + 15)
        snippet = "..." + content[start:end].replace("\n", " ") + "..."
        entry = {
            "type": "typo",
            "category": "typo",
            "category_name": "错别字",
            "level": "info",
            "severity": "info",
            "word": wrong,
            "wrong": wrong,
            "correct": right,
            "replacement": right,
            "msg": f"疑似错别字「{wrong}」",
            "suggestion": f"建议替换为「{right}」",
            "snippet": snippet,
            "context": snippet,
            "pos": match.start(),
            "start": match.start(),
            "end": match.end(),
        }
        issues.append(entry)
        typo_hits.append(entry)
        penalty += 2

    # 4. 标点规范检测
    punct_ok = True
    open_quotes = content.count("“")
    close_quotes = content.count("”")
    if open_quotes != close_quotes:
        punct_ok = False
        diff = abs(open_quotes - close_quotes)
        entry = {
            "type": "punctuation",
            "category": "punct",
            "category_name": "标点规范",
            "level": "warn",
            "severity": "warn",
            "word": "引号未闭合",
            "msg": f"中文双引号未完全成对（前引号“ 共 {open_quotes} 个，后引号” 共 {close_quotes} 个，相差 {diff} 处）",
            "suggestion": "建议检查对白结尾是否遗漏后引号",
            "snippet": "影响作家助手对白排版质感",
            "context": "影响作家助手对白排版质感",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        penalty += 4

    english_punct = re.findall(r'[,?!:;"]', content)
    if english_punct:
        punct_ok = False
        entry = {
            "type": "punctuation",
            "category": "punct",
            "category_name": "标点规范",
            "level": "info",
            "severity": "info",
            "word": "半角标点残留",
            "msg": f"正文中检测到 {len(english_punct)} 处半角英文标点符号",
            "suggestion": "建议转换为全角中文标点",
            "snippet": f"例如: {', '.join(sorted(set(english_punct))[:5])}",
            "context": f"例如: {', '.join(sorted(set(english_punct))[:5])}",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        penalty += 2

    # 5. 超长段落排版体感检测
    paragraphs = [p for p in content.split("\n\n") if p.strip()]
    long_paras: list[tuple[int, int]] = []
    for idx, para in enumerate(paragraphs, 1):
        p_len = len(para.replace("\u3000", "").strip())
        if p_len > 350:
            long_paras.append((idx, p_len))
    if long_paras:
        entry = {
            "type": "layout",
            "category": "punct",
            "category_name": "排版体感",
            "level": "info",
            "severity": "info",
            "word": "超长段落",
            "msg": f"存在 {len(long_paras)} 处超过 350 字的超长段落（如第 {long_paras[0][0]} 段达 {long_paras[0][1]} 字）",
            "suggestion": "移动端手机阅读建议拆分为 1-3 句话短段落，留白呼吸感更强",
            "snippet": "长段落容易导致读者跳读或流失",
            "context": "长段落容易导致读者跳读或流失",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        penalty += 3

    # 6. 七猫 20 字纯标题校验（当指定七猫或标题超长时提示）
    platforms = _build_platform_checks(title, char_count)
    qimao_info = platforms["qimao"]
    if not qimao_info["title_valid"] and (norm_platform == "qimao" or qimao_info["pure_title_len"] > QIMAO_MAX_PURE_TITLE_LEN):
        entry = {
            "type": "qimao_title",
            "category": "title",
            "category_name": "七猫标题校验",
            "level": "warn" if norm_platform == "qimao" else "info",
            "severity": "warn" if norm_platform == "qimao" else "info",
            "word": pure_title or "空标题",
            "msg": (
                f"七猫纯标题长度 {qimao_info['pure_title_len']} 字，超出 20 字上限"
                if qimao_info["pure_title_len"] > QIMAO_MAX_PURE_TITLE_LEN
                else "七猫纯标题不能为空"
            ),
            "suggestion": "七猫平台已前置第X章，请将纯标题精简至 20 字以内",
            "snippet": pure_title,
            "context": pure_title,
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        if norm_platform == "qimao":
            penalty += 5

    # 7. 字数评级
    word_status = "optimal"
    if char_count < 2000:
        entry = {
            "type": "word_count",
            "category": "length",
            "category_name": "篇幅字数",
            "level": "danger",
            "severity": "danger",
            "word": f"{char_count} 字",
            "msg": f"字数仅 {char_count} 字，低于最低签约与推荐线（2000字）",
            "suggestion": "建议充实剧情高潮或细节描写",
            "snippet": "达标建议区间：3500 - 5500 字",
            "context": "达标建议区间：3500 - 5500 字",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        word_status = "too_short"
        penalty += 15
    elif char_count < 3000:
        entry = {
            "type": "word_count",
            "category": "length",
            "category_name": "篇幅字数",
            "level": "info",
            "severity": "info",
            "word": f"{char_count} 字",
            "msg": f"当前字数 {char_count} 字，达到基本要求，扩展至 3500+ 字更易获推流",
            "suggestion": "黄金单章字数为 3500-5000 字",
            "snippet": "符合签约标准，推荐指数：良好",
            "context": "符合签约标准，推荐指数：良好",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        word_status = "acceptable"
    elif char_count > 6500:
        entry = {
            "type": "word_count",
            "category": "length",
            "category_name": "篇幅字数",
            "level": "warn",
            "severity": "warn",
            "word": f"{char_count} 字",
            "msg": f"单章字数达 {char_count} 字，篇幅偏长",
            "suggestion": "可考虑拆分为两章发布，提升完读率",
            "snippet": "超长章节可能降低读者单章完读率",
            "context": "超长章节可能降低读者单章完读率",
            "pos": 0,
            "start": -1,
            "end": -1,
        }
        issues.append(entry)
        layout_warnings.append(entry)
        word_status = "too_long"
        penalty += 5

    health_score = max(30, 100 - penalty)
    status = "pass"
    if any(i["level"] == "danger" for i in issues):
        status = "danger"
    elif any(i["level"] == "warn" for i in issues):
        status = "warn"

    quotes_matches = re.findall(r"“([^”]+)”", content)
    dialogue_chars = sum(len(q) for q in quotes_matches)
    dialogue_ratio = round((dialogue_chars / max(1, char_count)) * 100, 1)
    read_minutes = round(char_count / 400, 1)
    marked_html, mark_positions = _build_marked_html(content, issues)

    return {
        "score": health_score,
        "status": status,
        "platform": norm_platform,
        "word_status": word_status,
        "char_count": char_count,
        "dialogue_ratio": dialogue_ratio,
        "punct_ok": punct_ok,
        "paragraph_count": len(paragraphs),
        "est_read_time": read_minutes,
        "read_minutes": read_minutes,
        "typo_hits": typo_hits,
        "sensitive_hits": sensitive_hits,
        "layout_warnings": layout_warnings,
        "issues": issues,
        "issues_count": len(issues),
        "ready_to_publish": status != "danger",
        "platforms": platforms,
        "qimao_title_ok": qimao_info["title_valid"],
        "qimao_title_len": qimao_info["pure_title_len"],
        "marked_html": marked_html,
        "mark_positions": mark_positions,
    }


def clean_and_audit(
    markdown_text: str,
    chapter_filename: str = "",
    *,
    auto_fix_typos: bool = False,
    platform: str = "fanqie",
) -> dict[str, Any]:
    """一步完成三平台清洗与全维度机审，返回前后端统一的发布智审载荷。"""
    cleaned = clean_for_tomato(markdown_text, chapter_filename, auto_fix_typos=auto_fix_typos)
    audit = audit_for_tomato(cleaned, platform=platform)
    return {
        "ok": True,
        "platform": platform,
        "title": cleaned["title"],
        "pure_title": cleaned["pure_title"],
        "qimao_title_ok": audit["qimao_title_ok"],
        "qimao_title_len": audit["qimao_title_len"],
        "content": cleaned["content"],
        "char_count": cleaned["char_count"],
        "word_count": cleaned["word_count"],
        "line_count": cleaned["line_count"],
        "paragraph_count": audit["paragraph_count"],
        "dialogue_ratio": audit["dialogue_ratio"],
        "punct_ok": audit["punct_ok"],
        "read_minutes": audit["read_minutes"],
        "replaced_count": cleaned["replaced_count"],
        "marked_html": audit["marked_html"],
        "mark_positions": audit["mark_positions"],
        "platforms": audit["platforms"],
        "issues": audit["issues"],
        "audit": audit,
    }


# ----------------- 全本导出与油猴发书接口数据 -----------------


def export_tomato_zip(book_id: str, root_dir: Union[str, Path]) -> tuple[bytes, str]:
    """打包生成全本番茄发布分章 TXT ZIP（含 01_纯净正文/ 与 02_随章插图与作者有话说/）。"""
    bpath, btitle = novel_manager.get_book_path(book_id, root_dir)
    files = novel_manager.chapter_files(bpath)

    mem_zip = io.BytesIO()
    with zipfile.ZipFile(mem_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        readme = (
            f"《{btitle}》网文多平台发布规范专用分章包（含随章插图与作者有话说）\n"
            f"生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"总章节数：{len(files)} 章\n"
            "规范特性：\n"
            "1. 【01_纯净正文/】：无 Markdown 标记，段首自动双全角空格缩进，全角标点规范；\n"
            "2. 【02_随章插图与作者有话说/】：包含随章 16:9 二维水墨插画、作者有话说与互动章评。\n"
        )
        zf.writestr("发布说明.txt", readme.encode("utf-8"))

        used_names: set[str] = set()
        body_root = Path(bpath) / "01_正文"
        for fpath in files:
            cpath = Path(fpath)
            raw_text = cpath.read_text(encoding="utf-8-sig", errors="ignore")
            cleaned = clean_for_tomato(raw_text, cpath.name, auto_fix_typos=True)
            base_name = f"{cleaned['title']}.txt" if cleaned["title"] else cpath.stem + ".txt"
            base_name = re.sub(r'[\\/*?:"<>|]', "_", base_name)
            rel_parent = cpath.parent.relative_to(body_root).as_posix()
            arc_name = f"01_纯净正文/{base_name}"
            if arc_name in used_names and rel_parent not in ("", "."):
                arc_name = f"01_纯净正文/{rel_parent}/{base_name}"
            used_names.add(arc_name)

            file_body = f"{cleaned['title']}\n\n{cleaned['content']}\n"
            zf.writestr(arc_name, file_body.encode("utf-8"))

            rel_chap = cpath.relative_to(body_root).as_posix()
            extras = illustrations.get_chapter_extras(book_id, rel_chap, root_dir)
            if extras.get("meta"):
                chap_dir = extras["chap_dir"]
                illu_dir = os.path.join(bpath, "02_插图", chap_dir)
                illustrations.write_extras_zip(zf, illu_dir, extras["meta"], f"02_随章插图与作者有话说/{chap_dir}/")

    mem_zip.seek(0)
    return mem_zip.getvalue(), f"{btitle}_番茄发布包.zip"


def get_fanqie_publish_list(book_id: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """返回供油猴发书脚本使用的章节清单。"""
    bpath, btitle = novel_manager.get_book_path(book_id, root_dir)
    chapters = novel_manager.scan_chapters_incremental(bpath)
    list_data: list[dict[str, Any]] = []
    for idx, ch in enumerate(chapters, start=1):
        fname = ch["filename"]
        m = re.search(r"第(\d+)章", fname)
        c_num = int(m.group(1)) if m else idx
        list_data.append(
            {
                "rel_path": ch["rel_path"],
                "volume": ch["volume_name"],
                "filename": fname,
                "chapter_number": c_num,
                "title": ch["title"],
                "pure_title": extract_pure_title(ch["title"]),
                "char_count": ch["word_count"],
            }
        )
    return {"ok": True, "book": btitle, "book_id": Path(bpath).name, "chapters": list_data}


def get_fanqie_publish_payload(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """生成用于番茄/七猫/书旗后台一键自动填写的标准化发布包。"""
    bpath, btitle = novel_manager.get_book_path(book_id, root_dir)
    abs_path, rel_path = novel_manager.resolve_chapter_path(bpath, chapter_ref, allow_fuzzy=True)
    actual_fname = abs_path.name
    raw_text = abs_path.read_text(encoding="utf-8-sig")
    cleaned = clean_for_tomato(raw_text, actual_fname, auto_fix_typos=True)

    m_num = re.search(r"第(\d+)章", actual_fname)
    chapter_num = int(m_num.group(1)) if m_num else 1
    full_title = cleaned["title"]
    chapter_title = extract_pure_title(full_title)

    extras = illustrations.get_chapter_extras(book_id, rel_path, root_dir)
    meta = extras.get("meta") or {}
    author_note = str(meta.get("author_note", ""))
    comments = list(meta.get("chapter_comments", meta.get("comments", [])) or [])
    if extras.get("notes_stale"):
        author_note = ""
        comments = []

    if comments and not author_note.strip():
        author_note = "【互动话题】\n" + "\n".join(f"{i + 1}. {c}" for i, c in enumerate(comments[:3]))
    elif comments and "【互动话题】" not in author_note and "【本章互动话题】" not in author_note:
        author_note = (
            author_note.strip()
            + "\n\n【本章互动话题】\n"
            + "\n".join(f"{i + 1}. {c}" for i, c in enumerate(comments[:3]))
        )

    identity = novel_manager.chapter_identity(book_id, rel_path, root_dir)
    return {
        "ok": True,
        "book": btitle,
        "rel_path": rel_path,
        "filename": actual_fname,
        "chapter_number": chapter_num,
        **identity,
        "chapter_title": chapter_title,
        "full_title": full_title,
        "qimao_title_ok": len(chapter_title) <= QIMAO_MAX_PURE_TITLE_LEN,
        "content": cleaned["content"],
        "author_note": author_note,
        "comments": comments,
        "notes_stale": bool(extras.get("notes_stale")),
        "illustrations_stale": bool(extras.get("illustrations_stale")),
        "char_count": cleaned["char_count"],
        "line_count": cleaned["line_count"],
        "replaced_count": cleaned["replaced_count"],
    }


def get_novel_creation_metadata(book_id: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """提取用于书旗/七猫/番茄新书建档一键填写的元数据（无硬编码特定书名）。"""
    bpath, btitle = novel_manager.get_book_path(book_id, root_dir)
    meta = novel_manager.read_book_meta(bpath, book_id)
    settings_dir = Path(bpath) / "00_设定集"

    synopsis_candidates: list[Path] = [
        settings_dir / "作品简介与宣推文案.md",
        settings_dir / "00_作品简介.md",
        settings_dir / "简介.md",
    ]
    if settings_dir.is_dir():
        synopsis_candidates.extend(sorted(settings_dir.glob("*简介*.md")))
        synopsis_candidates.extend(sorted(settings_dir.glob("*文案*.md")))

    full_text = ""
    for cand in synopsis_candidates:
        if cand.is_file():
            try:
                content = cand.read_text(encoding="utf-8-sig").strip()
                if len(content) > 20:
                    full_text = content
                    break
            except OSError:
                continue

    synopsis_main = ""
    if full_text:
        m = re.search(r"## 一、[^\n]*\n\n([\s\S]*?)(?:\n\n\*{3}\n\n## 二、|$)", full_text)
        if m:
            synopsis_main = m.group(1).replace("**", "").replace("* ", "• ").strip()
        else:
            synopsis_main = full_text.strip()
    if not synopsis_main:
        synopsis_main = str(meta.get("description", "")).strip()

    if synopsis_main and 100 <= len(synopsis_main) <= 500:
        condensed = synopsis_main
    elif synopsis_main and len(synopsis_main) > 500:
        condensed = synopsis_main[:480] + "..."
    elif synopsis_main:
        genre_str = str(meta.get("genre", "精彩连载作品"))
        condensed = f"【精品力作 · {genre_str}】\n{synopsis_main}\n本作品剧情紧凑，伏笔环环相扣，热血感动兼备，敬请品阅！"
        if len(condensed) < 100:
            condensed = condensed + "。" * (105 - len(condensed))
    else:
        condensed = (
            f"【精品力作】\n《{btitle}》精彩上线！世界观宏大，情节跌宕起伏，人物性格鲜明。"
            "主线冲突紧凑高能，伏笔层层递进，扣人心弦的传奇故事就此展开，邀您共赴精彩旅程！"
        )
        if len(condensed) < 100:
            condensed = condensed + "。" * (105 - len(condensed))

    short_title = btitle[:15] if len(btitle) > 15 else btitle

    # 动态从人物设定文档解析核心主角名
    roles: list[str] = []
    char_candidates = [settings_dir / "02_核心人物与关系阵营.md"]
    if settings_dir.is_dir():
        char_candidates.extend(sorted(settings_dir.glob("*人物*.md")))
    for char_file in char_candidates:
        if not char_file.is_file():
            continue
        try:
            c_content = char_file.read_text(encoding="utf-8-sig")
            p_m = re.search(r"主角(?:档案)?[:：\s]+([^\s（(【\n/]+)", c_content)
            if p_m and p_m.group(1).strip() not in roles:
                roles.append(p_m.group(1).strip())
            p_all = re.findall(
                r"(?:###|##|- \*\*)\s*(?:[0-9一二三四五六七八九十]+[、.]\s*)?([^\n:：*（(【/]{2,5})(?:（|\(|【)",
                c_content,
            )
            skip_words = (
                "主角",
                "档案",
                "后世",
                "今生",
                "核心",
                "特质",
                "画像",
                "能力",
                "战略",
                "灵魂",
                "灯塔",
                "阵营",
                "我方",
                "敌方",
                "反派",
                "重要",
                "定位",
                "支柱",
            )
            for name in p_all:
                cleaned_name = name.strip()
                if cleaned_name and not any(k in cleaned_name for k in skip_words) and cleaned_name not in roles:
                    roles.append(cleaned_name)
                    if len(roles) >= 2:
                        break
            if roles:
                break
        except OSError:
            continue
    if not roles:
        roles = ["主角"]

    genre_raw = str(meta.get("genre", ""))
    category = "都市"
    if any(k in genre_raw or k in btitle for k in ("科幻", "量子", "星舰", "宇宙", "物理")):
        category = "科幻高武" if "武" in genre_raw else "玄幻脑洞"
    elif any(k in genre_raw or k in btitle for k in ("历史", "大秦", "大明", "三国", "抗战", "民国")):
        category = "历史架空" if ("架空" in genre_raw or "脑洞" in genre_raw) else "历史纪实"
    elif any(k in genre_raw or k in btitle for k in ("仙侠", "修仙", "修真", "洪荒")):
        category = "仙侠修真"
    elif any(k in genre_raw or k in btitle for k in ("玄幻", "异世", "系统", "无敌")):
        category = "玄幻脑洞"

    tags = list(meta.get("tags") or [])
    if not tags:
        tags = [category]
        if "历史" in genre_raw or "历史" in category:
            tags.extend(["穿越", "热血", "智商在线"])
        elif "科幻" in genre_raw or "玄幻" in category:
            tags.extend(["穿越", "系统", "脑洞", "无敌"])
        else:
            tags.extend(["热血", "爽文", "剧情向"])
        tags = list(dict.fromkeys(tags))[:5]

    return {
        "ok": True,
        "book": btitle,
        "title": btitle,
        "novel_type": meta.get("novel_type", "million_long"),
        "short_title": short_title,
        "category": category,
        "target_reader": "男生",
        "tags": tags,
        "roles": roles[:2],
        "status": "已完结" if meta.get("status") == "completed" else "连载中",
        "contest": "不参加",
        "synopsis": synopsis_main or condensed,
        "synopsis_condensed": condensed,
    }


# ----------------- 油猴模板与云端只读 HMAC 令牌 -----------------


def userscript_template_path() -> Path:
    """定位内置的 fanqie_publisher.user.js 模板（兼容源码与 PyInstaller 打包）。"""
    local_path = Path(__file__).with_name("fanqie_publisher.user.js")
    if local_path.is_file():
        return local_path
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        for rel in (
            Path("backend/novel/fanqie_publisher.user.js"),
            Path("fanqie_publisher.user.js"),
        ):
            cand = Path(meipass) / rel
            if cand.is_file():
                return cand
    return local_path


def derive_publish_ro_token(
    device_key: str,
    purpose: str = PUBLISH_RO_PURPOSE,
) -> str:
    """由云端 PERSONAL_DEVICE_KEY 派生仅限发书只读接口使用的 HMAC-SHA256 令牌。"""
    if not isinstance(device_key, str) or not device_key.strip():
        raise ValueError("派生只读发书令牌需要非空设备密钥")
    return hmac.new(
        device_key.strip().encode("utf-8"),
        purpose.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_publish_ro_token(
    token: str,
    device_key: str,
    purpose: str = PUBLISH_RO_PURPOSE,
) -> bool:
    """常量时间校验油猴只读派生令牌。"""
    if not isinstance(token, str) or not token.strip() or not isinstance(device_key, str) or not device_key.strip():
        return False
    expected = derive_publish_ro_token(device_key, purpose=purpose)
    return hmac.compare_digest(token.strip(), expected)


def render_fanqie_userscript(
    *,
    hub_url: str = "http://127.0.0.1:18666",
    token: str = "",
    default_book: str = "",
    extra_connect_hosts: Optional[Sequence[str]] = None,
) -> str:
    """读取内置油猴发布脚本模板，按需注入中枢地址、只读 HMAC 令牌、默认书名与 @connect 主机。"""
    template_file = userscript_template_path()
    if not template_file.is_file():
        raise FileNotFoundError(f"未找到内置油猴模板文件：{template_file}")
    script = template_file.read_text(encoding="utf-8")

    clean_hub_url = str(hub_url or "http://127.0.0.1:18666").strip().rstrip("/")
    parsed = urllib.parse.urlparse(clean_hub_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("hub_url 必须为合法的 HTTP/HTTPS 地址")

    # 动态补全 @connect 白名单（不硬编码生产 IP）
    connect_hosts: list[str] = []
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        connect_hosts.append(parsed.hostname)
    if extra_connect_hosts:
        for host in extra_connect_hosts:
            cleaned_host = str(host or "").strip()
            if cleaned_host and re.fullmatch(r"[A-Za-z0-9.\-:]+", cleaned_host):
                if cleaned_host not in connect_hosts and cleaned_host not in ("127.0.0.1", "localhost"):
                    connect_hosts.append(cleaned_host)
    if connect_hosts:
        inject_lines = "\n".join(f"// @connect      {h}" for h in connect_hosts)
        script = script.replace("// @connect      localhost", f"// @connect      localhost\n{inject_lines}", 1)

    # 安全 JSON 序列化注入，杜绝字符串转义与脚本注入风险
    js_hub = json.dumps(clean_hub_url, ensure_ascii=False)
    js_token = json.dumps(str(token or ""), ensure_ascii=False)
    js_book = json.dumps(str(default_book or ""), ensure_ascii=False)

    script = script.replace(
        "hubUrl: GM_getValue('hub_url', '__MOSHU_HUB_URL__')",
        f"hubUrl: GM_getValue('hub_url', {js_hub})",
        1,
    )
    script = script.replace(
        "token: GM_getValue('hub_token', '')",
        f"token: {js_token}",
        1,
    )
    script = script.replace(
        "bookName: GM_getValue('book_name', '__MOSHU_DEFAULT_BOOK__')",
        f"bookName: GM_getValue('book_name', {js_book})",
        1,
    )
    return script
