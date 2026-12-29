// 共享前端组件内存编译与虚拟 DOM 挂载辅助（强制使用 fs.realpathSync.native 兼容 Windows d:\ / D:\ 盘符大小写）
import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import vuePlugin from "@vitejs/plugin-vue";
import { createRenderer, h, nextTick, reactive, ref } from "vue";

if (typeof globalThis.Document === "undefined") {
  globalThis.Document = class Document {};
}
if (typeof globalThis.ShadowRoot === "undefined") {
  globalThis.ShadowRoot = class ShadowRoot {};
}

const frontendRoot = realpathSync.native(fileURLToPath(new URL("../", import.meta.url)));

const compiledCache = new Map();

export async function compileComponent(relPath) {
  if (compiledCache.has(relPath)) return compiledCache.get(relPath);
  const entryPath = realpathSync.native(fileURLToPath(new URL(`../src/${relPath}`, import.meta.url)));
  const result = await build({
    root: frontendRoot,
    configFile: false,
    publicDir: false,
    logLevel: "silent",
    plugins: [vuePlugin()],
    build: {
      write: false,
      minify: false,
      lib: { entry: entryPath, formats: ["es"] },
      rollupOptions: {
        external: ["vue", "lucide-vue-next"],
        output: { paths: (id) => import.meta.resolve(id) }
      }
    }
  });
  const { output } = Array.isArray(result) ? result[0] : result;
  const js = output.find((chunk) => chunk.isEntry).code;
  const mod = (await import(`data:text/javascript;base64,${Buffer.from(js).toString("base64")}`)).default;
  compiledCache.set(relPath, mod);
  return mod;
}

export function createMemoryStorage() {
  const map = new Map();
  return {
    get length() {
      return map.size;
    },
    key(i) {
      return [...map.keys()][i] ?? null;
    },
    getItem(k) {
      const key = String(k);
      return map.has(key) ? map.get(key) : null;
    },
    setItem(k, v) {
      map.set(String(k), String(v));
    },
    removeItem(k) {
      map.delete(String(k));
    },
    clear() {
      map.clear();
    },
    dump() {
      return Object.fromEntries(map.entries());
    }
  };
}

export function installTestStorages() {
  const ls = createMemoryStorage();
  const ss = createMemoryStorage();
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: ls });
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: ss });
  return { localStorage: ls, sessionStorage: ss };
}

export function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export async function flushPromises() {
  await new Promise((r) => setImmediate(r));
  await nextTick();
  await new Promise((r) => setImmediate(r));
  await nextTick();
}

function makeNode(tag, text = "") {
  const el = Object.assign(new EventTarget(), {
    tag,
    text,
    children: [],
    props: {},
    style: {},
    hidden: false,
    scrollTop: 0,
    clientWidth: 400,
    clientHeight: 560,
    scrollHeight: 20,
    value: "",
    focus() {},
    getBoundingClientRect() {
      return { left: 0, top: 0, right: 400, bottom: 560, width: 400, height: 560 };
    },
    scrollTo() {},
    appendChild() {},
    removeChild() {},
    querySelectorAll() {
      return [];
    },
    setSelectionRange(start, end) {
      this.selectionStart = start;
      this.selectionEnd = end;
    },
    scrollIntoView() {},
    getRootNode() {
      return this.parent ? this.parent.getRootNode() : this;
    }
  });
  if (tag === "dialog") {
    Object.assign(el, {
      open: false,
      showModal() {
        this.open = true;
      },
      close() {
        this.open = false;
      }
    });
  }
  return el;
}

function removeNode(n) {
  if (n.parent) {
    const idx = n.parent.children.indexOf(n);
    if (idx >= 0) n.parent.children.splice(idx, 1);
  }
  n.parent = null;
}

function insertNode(n, parent, anchor = null) {
  removeNode(n);
  const idx = parent.children.indexOf(anchor);
  parent.children.splice(idx < 0 ? parent.children.length : idx, 0, n);
  n.parent = parent;
}

export function mountComponent(t, Component, initialProps = {}, { fetchRoute } = {}) {
  const body = makeNode("body");
  const root = makeNode("root");
  const compRef = ref(null);
  const calls = [];

  if (fetchRoute) {
    t.mock.method(globalThis, "fetch", async (path, opts = {}) => {
      calls.push([String(path), opts]);
      const res = await fetchRoute(String(path), opts);
      return res instanceof Response ? res : Response.json(res);
    });
  }

  const renderer = createRenderer({
    insert: insertNode,
    remove: removeNode,
    createElement: (tag) => makeNode(tag),
    createText: (s) => makeNode("#text", s),
    createComment: () => makeNode("#comment"),
    setText(n, s) {
      n.text = s;
    },
    setElementText(n, s) {
      n.text = s;
      n.children = [];
    },
    patchProp(n, k, _prev, v) {
      n.props[k] = v;
      if (k === "value" && v !== undefined) n.value = v;
    },
    parentNode: (n) => n.parent,
    nextSibling: (n) => n.parent?.children[n.parent.children.indexOf(n) + 1],
    querySelector: () => body,
    insertStaticContent(s, p, a) {
      const n = makeNode("#static", s);
      insertNode(n, p, a);
      return [n, n];
    }
  });

  const state = reactive({ ...initialProps });
  const app = renderer.createApp({
    render: () => h(Component, { ...state, ref: compRef })
  });
  app.mount(root);
  t.after(() => app.unmount());

  const all = (n) => [n, ...n.children.flatMap(all)];
  const allWithBody = () => [...all(root), ...all(body)];
  const textOf = (n = root) => all(n).map((x) => x.text).join("");
  const fullText = () => allWithBody().map((x) => x.text).join("");
  const nodes = (tag) => allWithBody().filter((n) => n.tag === tag);
  const byClass = (cls) =>
    allWithBody().filter((n) => String(n.props.class || "").split(/\s+/).includes(cls));
  const button = (predicate) =>
    nodes("button").find((b) => (typeof predicate === "string" ? textOf(b).includes(predicate) : predicate(b)));

  async function click(predicate) {
    const b = button(predicate);
    if (!b) throw new Error(`missing button: ${predicate}`);
    if (b.props.disabled === true) throw new Error(`disabled button: ${predicate}`);
    await b.props.onClick?.({ stopPropagation() {}, preventDefault() {}, currentTarget: b, target: b });
    await flushPromises();
  }

  async function type(inputNode, value) {
    inputNode.value = value;
    inputNode.props["onUpdate:modelValue"]?.(value);
    inputNode.props.onInput?.({ target: inputNode, currentTarget: inputNode });
    inputNode.dispatchEvent(new Event("input"));
    await flushPromises();
  }

  return { root, body, state, compRef, calls, textOf, fullText, nodes, byClass, button, click, type };
}
