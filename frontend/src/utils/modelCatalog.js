const effortVariant = /-(low|medium|high|xhigh|max|ultra)$/i;
const effortSuffix = /\s*\((low|medium|high|xhigh|max|ultra)\)\s*$/i;

export function catalogModels(engine) {
  const models = Array.isArray(engine?.models) ? engine.models : [];
  if (engine?.id !== "antigravity") return models;
  const groups = new Map();
  for (const model of models) {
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
  return [...groups.values()].map(group => {
    const first = group[0];
    if (!effortVariant.test(first.id)) return first;
    const available = group.filter(model => !model.disabled);
    const representative = available.find(model => model.is_default) || available[0] || first;
    const effortModels = Object.fromEntries(available.map(model => [model.id.match(effortVariant)[1].toLowerCase(), model.id]));
    for (const [effort, id] of Object.entries(representative.effort_models || {})) {
      if (!models.some(model => model.id === id && model.disabled)) effortModels[effort] = id;
    }
    return {
      ...representative,
      name: (representative.name || representative.id.replace(effortVariant, "")).replace(effortSuffix, ""),
      aliases: group.map(model => model.id),
      effort_models: effortModels,
      efforts: Object.keys(effortModels).map(id => ({ id, name: id }))
    };
  });
}

export function modelForId(models, id) {
  return models.find(model => model.id === id || model.aliases?.includes(id));
}

export function chosenEffort(model, preferred) {
  const efforts = model?.efforts || [];
  return efforts.find(item => item.id === preferred)?.id
    ?? efforts.find(item => item.id === model?.default_effort)?.id
    ?? efforts[0]?.id
    ?? model?.default_effort
    ?? "";
}

export function effortDisplayLabel(id, fallbackName = "") {
  const map = {
    low: "低 (快速响应)",
    medium: "中 (均衡思考)",
    high: "高 (深度推演)",
    xhigh: "超高 (极限思考)",
    max: "最高",
    ultra: "Ultra",
    default: "模型内置思考"
  };
  return map[id] || fallbackName || id || "均衡";
}
