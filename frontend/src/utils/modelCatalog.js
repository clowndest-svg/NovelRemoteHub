// AI 执行引擎模型目录归一化（兼容 name/label 与字符串/对象思考深度配置）

const effortVariant = /-(none|low|medium|high|xhigh|max|ultra)$/i;
const effortSuffix = /\s*\((none|low|medium|high|xhigh|max|ultra)\)\s*$/i;

const MODEL_FALLBACK_LABELS = {
  "deepseek-flash": "deepseek-flash（DeepSeek-V4.1-Flash 官方主力）",
  "deepseek-v4-pro": "deepseek-v4-pro（DeepSeek-V4-Pro 旗舰推演）"
};

function normalizeEfforts(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      if (typeof item === "string") return { id: item, name: effortDisplayLabel(item) };
      if (item && typeof item === "object" && item.id) {
        return { id: String(item.id), name: String(item.name || item.label || effortDisplayLabel(item.id)) };
      }
      return null;
    })
    .filter(Boolean);
}

export function catalogModels(engine) {
  const models = Array.isArray(engine?.models) ? engine.models : [];
  const normalized = models.map((m) => {
    const id = String(m.id || "");
    const rawName = String(m.name || m.label || "");
    const name = rawName && rawName !== id ? rawName : MODEL_FALLBACK_LABELS[id] || id;
    return {
      ...m,
      id,
      name,
      efforts: normalizeEfforts(m.efforts)
    };
  });

  if (engine?.id !== "antigravity") return normalized;

  const groups = new Map();
  for (const model of normalized) {
    const variant = model.id.match(effortVariant);
    if (!variant) {
      groups.set(model.id, [model]);
      continue;
    }
    const family = model.id.replace(effortVariant, "");
    const group = groups.get(family) || [];
    group.push(model);
    groups.set(family, group);
  }
  return [...groups.values()].map((group) => {
    const first = group[0];
    if (!effortVariant.test(first.id)) return first;
    const available = group.filter((model) => !model.disabled);
    const representative = available.find((model) => model.is_default) || available[0] || first;
    const effortModels = Object.fromEntries(
      available.map((model) => [model.id.match(effortVariant)[1].toLowerCase(), model.id])
    );
    for (const [effort, id] of Object.entries(representative.effort_models || {})) {
      if (!normalized.some((model) => model.id === id && model.disabled)) effortModels[effort] = id;
    }
    return {
      ...representative,
      name: (representative.name || representative.id.replace(effortVariant, "")).replace(effortSuffix, ""),
      aliases: group.map((model) => model.id),
      effort_models: effortModels,
      efforts: Object.keys(effortModels).map((id) => ({ id, name: effortDisplayLabel(id) }))
    };
  });
}

export function modelForId(models, id) {
  return models.find((model) => model.id === id || model.aliases?.includes(id));
}

export function chosenEffort(model, preferred) {
  const efforts = model?.efforts || [];
  return (
    efforts.find((item) => item.id === preferred)?.id ??
    efforts.find((item) => item.id === model?.default_effort)?.id ??
    efforts[0]?.id ??
    model?.default_effort ??
    ""
  );
}

export function effortDisplayLabel(id, fallbackName = "") {
  const map = {
    none: "极速 / 不思考 (关闭 Thinking)",
    low: "低 (快速响应)",
    medium: "中 (均衡思考)",
    high: "高 (深度推演)",
    xhigh: "超高 (极限思考)",
    max: "极限思考 (Max)",
    ultra: "Ultra",
    default: "模型内置思考"
  };
  return map[id] || fallbackName || id || "均衡";
}
