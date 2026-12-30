const test = require("node:test"),
  assert = require("node:assert/strict"),
  Module = require("node:module");
const original = Module._load;
Module._load = function (id, ...args) {
  if (id === "obsidian")
    return {
      Plugin: class {},
      ItemView: class {},
      Modal: class {},
      PluginSettingTab: class {},
      Notice: class {},
    };
  return original.call(this, id, ...args);
};
const {
  default: Pulse,
  backendCommand,
  portableRoot,
  suggestedRoot,
  pageLinks,
  outputTitle,
  noteMarkdown,
  saveNote,
  select,
  taskMarkdown,
  taskDate,
  parseTask,
  monthDays,
  paragraphs,
} = require("./main.js");
Module._load = original;
global.window = global;
test("startup, no duplicate work, close collects once, no further requests", async () => {
  const p = new Pulse(),
    calls = [];
  let ready, quit;
  p.app = {
    workspace: {
      onLayoutReady: (f) => (ready = f),
      on: (event, f) => {
        assert.equal(event, "quit");
        quit = f;
      },
    },
  };
  p.loadData = async () => ({ root: "/test", model: true, firstOpen: false });
  for (const key of [
    "registerView",
    "addSettingTab",
    "addRibbonIcon",
    "addCommand",
    "registerEvent",
  ])
    p[key] = () => {};
  p.repaint = async () => {};
  p.call = async (op, x) => {
    calls.push([op, x?.closing]);
    return { processed: false };
  };
  await p.onload();
  ready();
  await p.sync();
  await new Promise((r) => setImmediate(r));
  let task;
  quit({ addPromise: (f) => (task = f) });
  await task;
  await p.sync();
  await p.quit();
  assert.deepEqual(calls, [
    ["collect", undefined],
    ["next", undefined],
    ["collect", true],
  ]);
});
test("external model off until enabled", async () => {
  const p = new Pulse(),
    calls = [];
  p.settings.root = "/test";
  p.repaint = async () => {};
  p.call = async (op) => {
    calls.push(op);
    return {};
  };
  await p.sync();
  assert.deepEqual(calls, ["collect"]);
  p.onunload();
});
test(
  "real local Python pipe, no network",
  { skip: !process.env.SEU_TEST_ROOT },
  async () => {
    const p = new Pulse();
    p.settings.root = process.env.SEU_TEST_ROOT;
    const rows = await p.call("feed");
    assert.ok(Array.isArray(rows));
    p.stop();
  },
);
test("publication, Monday boundary and today", () => {
  const rows = ["20", "21", "25", "26"].map((id) => ({
    id,
    published: "2026-12-" + id,
    important: id === "21",
  }));
  assert.deepEqual(
    [0, 1, 2, 2].map((mode, i) =>
      select(rows, mode, i !== 3, "2026-12-25").map((r) => r.id),
    ),
    [["21"], ["26", "25", "21", "20"], ["25", "21"], ["25"]],
  );
});
test("task note, earliest deadline, event, unknown and calendar", () => {
  const node = (name, value) => ({ name, time: { value } });
  const time_nodes = [node("讲座时间", "2026-12-25")];
  const row = {
    title: "奥利尔",
    url: "https://jwc.seu.edu.cn/",
    matters: [{ matter_id: "secret", time_nodes }],
  };
  assert.equal(taskDate({ matters: [] }), "");
  assert.equal(taskDate(row), "2026-12-25");
  time_nodes.push(
    node("审核截止", "2027-02-22"),
    node("报名截止", "2027-02-19"),
  );
  const note = taskMarkdown(row);
  assert.ok(!note.includes("secret"));
  assert.deepEqual(parseTask(note), {
    title: "奥利尔",
    date: "2027-02-19",
    source: row.url,
    done: false,
  });
  assert.equal(parseTask(note.replace("[ ]", "[x]")).done, true);
  assert.equal(monthDays("2027-02")[18], "2027-02-19");
  assert.ok(monthDays("2028-02").includes("2028-02-29"));
  assert.deepEqual(paragraphs("说明。第一项。"), ["说明。", "第一项。"]);
});
test("custom views leave Obsidian's open lifecycle intact", async () => {
  const p = new Pulse(),
    views = [];
  p.loadData = async () => ({});
  p.app = { workspace: { on() {}, onLayoutReady() {} } };
  for (const k of [
    "addCommand",
    "addRibbonIcon",
    "registerEvent",
    "addSettingTab",
  ])
    p[k] = () => {};
  p.registerView = (type, make) => views.push(make({}));
  await p.onload();
  assert.equal(views.length, 3);
  for (const view of views)
    assert.equal(Object.hasOwn(Object.getPrototypeOf(view), "open"), false);
});
test("ordinary message calls chat directly and proposal waits for confirmation", async () => {
  const p = new Pulse(),
    calls = [],
    buttons = {};
  let chat;
  p.app = { workspace: { on() {}, onLayoutReady() {} } };
  p.loadData = async () => ({});
  for (const k of [
    "addCommand",
    "addRibbonIcon",
    "registerEvent",
    "addSettingTab",
  ])
    p[k] = () => {};
  p.registerView = (id, make) => {
    if (id === "seu-pulse-chat") chat = make({});
  };
  await p.onload();
  chat.bubble = () => ({
    empty() {},
    setText() {},
    createEl(_, props) {
      if (!props) return { appendText() {} };
      return (buttons[props.text] = {});
    },
  });
  p.repaint = async () => {};
  p.call = async (op, req) => {
    calls.push([op, req]);
    if (op === "feed") return [];
    if (op === "profile") return {};
    return {
      answer: "建议",
      proposal: {
        changes: [{ key: "major", value: "数学" }],
        labels: ["专业"],
        revision: "initial",
      },
    };
  };
  p.settings.allowProfileChanges = true;
  await chat.reply("我想修改兴趣");
  assert.deepEqual(
    calls.map((x) => x[0]),
    ["chat"],
  );
  assert.equal(calls[0][1].shareProfile, true);
  let copied;
  const old = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    Object.defineProperty(globalThis, "navigator", {
      configurable: true,
      value: {
        clipboard: {
          writeText: async (value) => {
            copied = value;
          },
        },
      },
    });
    await buttons["复制回答"].onclick();
    assert.equal(copied, "建议");
  } finally {
    if (old) Object.defineProperty(globalThis, "navigator", old);
    else delete globalThis.navigator;
  }
  await buttons["确认修改"].onclick();
  assert.equal(calls[1][0], "profile");
  assert.equal(calls[1][1].revision, "initial");
  await chat.reply("你好");
  assert.equal(calls.at(-1)[0], "chat");
  assert.deepEqual(calls.at(-1)[1].history, []);
  assert.equal("guidance" in calls.at(-1)[1], false);
  chat.turns = [{ question: "我的问题", answer: "不要带上" }];
  chat.previous = ["ref"];
  chat.results = ["notice"];
  await chat.reply("整理", [], "summary");
  const summary = calls.at(-1)[1];
  assert.deepEqual(summary.history, [{ question: "我的问题" }]);
  assert.equal(summary.summarizePreferences, true);
  assert.deepEqual(summary.previous, []);
  await chat.reply("专业改为数学", [], "edit");
  assert.equal(calls.at(-1)[1].interview, true);
  assert.deepEqual(calls.at(-1)[1].history, []);
  await chat.reply("这次只找欧洲项目");
  assert.equal(calls.at(-1)[1].interview, false);
  assert.equal(calls.at(-1)[1].summarizePreferences, false);
  assert.deepEqual(calls.at(-1)[1].previous, ["ref"]);
  assert.deepEqual(calls.at(-1)[1].history, [{ question: "我的问题", answer: "不要带上" }]);
  assert.equal(p.settings.scope.discover, true);
  p.settings.scope.discover = false;
  const before = calls.length;
  await chat.reply("查计软智主页");
  assert.equal(calls.length, before);
  await buttons["本次允许"].onclick();
  assert.equal(calls.at(-1)[1].discoverOnce, true);
  assert.ok(!p.settings.scope.discover);
});

test("todo tool shows a draft, rechecks date and writes only on confirmation", async () => {
  const p = new Pulse(),
    buttons = {};
  let chat,
    writes = 0;
  p.app = { workspace: { on() {}, onLayoutReady() {} } };
  p.loadData = async () => ({});
  for (const k of [
    "addCommand",
    "addRibbonIcon",
    "registerEvent",
    "addSettingTab",
  ])
    p[k] = () => {};
  p.registerView = (type, make) => {
    if (type === "seu-pulse-chat") chat = make({});
  };
  await p.onload();
  chat.bubble = () => ({
    empty() {},
    setText() {},
    createDiv() {},
    createEl(_, props) {
      if (!props) return { appendText() {} };
      return (buttons[props.text] = {});
    },
  });
  const row = { id: "real", title: "牛津", matters: [] };
  p.call = async (op) =>
    op === "feed"
      ? [row]
      : { answer: "待确认", todo: { id: "real", title: "牛津" } };
  p.createTask = async (r) => {
    assert.equal(r.id, "real");
    writes++;
  };
  await chat.reply("帮我为牛津项目建待办");
  assert.equal(writes, 0);
  await buttons["确认创建待办"].onclick();
  assert.equal(writes, 1);
  await chat.reply("帮我为牛津项目建待办");
  row.matters = [
    { time_nodes: [{ name: "报名截止", time: { value: "2027-02-19" } }] },
  ];
  await buttons["确认创建待办"].onclick();
  assert.equal(writes, 1);
});
test("changing scope invalidates old context and responses", async () => {
  const p = new Pulse();
  let chat, resolve;
  p.loadData = async () => ({});
  p.app = { workspace: { on() {}, onLayoutReady() {} } };
  for (const k of [
    "addCommand",
    "addRibbonIcon",
    "registerEvent",
    "addSettingTab",
  ])
    p[k] = () => {};
  p.registerView = (type, make) => {
    if (type === "seu-pulse-chat") chat = make({});
  };
  await p.onload();
  chat.turns = [{ question: "old", answer: "stale" }];
  chat.results = ["id"];
  chat.previous = ["ref"];
  let message;
  chat.bubble = () => ({
    setText(s) {
      message = s;
    },
  });
  p.call = () => new Promise((r) => (resolve = r));
  const pending = chat.reply("查通知");
  chat.resetScope();
  resolve({ answer: "旧回答" });
  await pending;
  assert.match(message, /旧回复已丢弃/);
  for (const field of ["results", "previous", "turns"])
    assert.deepEqual(chat[field], []);
});
test("assistant menus keep drafts, context and sharing separate", async () => {
  const p = new Pulse(), buttons = {}, menus = [];
  let chat, draft, saved;
  p.loadData = async () => ({ root: "test" });
  p.saveData = async (data) => { saved = data; };
  p.app = { workspace: { on() {}, onLayoutReady() {}, getLeavesOfType: () => [{ view: chat }] } };
  for (const k of ["addCommand", "addRibbonIcon", "registerEvent", "addSettingTab"])
    p[k] = () => {};
  p.registerView = (type, make) => {
    if (type === "seu-pulse-chat") chat = make({});
  };
  await p.onload();
  class Element {
    addClass() {}
    addEventListener() {}
    setAttribute() {}
    setText(text) { this.text = text; }
    empty() { this.cleared = true; }
    focus() {}
    querySelector() { return null; }
    querySelectorAll() { return []; }
    createDiv() { return new Element(); }
    createEl(tag, props = {}) {
      const el = new Element();
      if (tag === "summary") menus.push(props.text);
      if (tag === "button") buttons[props.text] = el;
      if (tag === "textarea" && !draft) draft = el;
      return el;
    }
  }
  chat.contentEl = new Element();
  await chat.onOpen();
  assert.deepEqual(menus, ["个人画像", "通知管理", "对话管理"]);
  assert.equal(buttons["聊聊偏好"], undefined);
  draft.value = "帮我查冯磊老师的论文";
  assert.equal(chat.editButton.text, "允许修改画像 · 关");
  await buttons["编辑画像"].onclick();
  assert.equal(buttons["生成修改建议"], undefined);
  await assert.rejects(p.call("profile", { change: [] }), /允许修改画像/);
  await chat.editButton.onclick();
  assert.equal(saved.allowProfileChanges, true);
  await buttons["编辑画像"].onclick();
  await buttons["取消"].onclick();
  assert.equal(draft.value, "帮我查冯磊老师的论文");
  await chat.editButton.onclick();
  assert.equal(saved.allowProfileChanges, false);
  p.settings.scope.search_url = "https://example.org/search";
  await chat.internetButton.onclick();
  assert.equal(saved.scope.internet, true);
  assert.equal(chat.internetButton.text, "允许访问外网 · 开");
  await chat.internetButton.onclick();
  assert.equal(saved.scope.internet, false);
  assert.equal(saved.scope.online, true);
  assert.equal(saved.scope.search_url, "https://example.org/search");
  let request;
  p.call = async (_, req) => { request = req; return { error: "test" }; };
  await chat.reply("按我的兴趣推荐活动");
  assert.equal(request.shareProfile, true);
  assert.equal(request.allowProfileChanges, false);
  chat.turns = [{ question: "旧问题", answer: "旧回答" }];
  await buttons["清空上下文"].onclick();
  assert.deepEqual(chat.turns, []);
  assert.equal(chat.history.cleared, undefined);
  assert.equal(draft.value, "帮我查冯磊老师的论文");
  await buttons["新对话"].onclick();
  assert.equal(chat.history.cleared, true);
  assert.equal(draft.value, "");
});
test("approved page extraction and isolated Markdown output", async () => {
  assert.deepEqual(pageLinks("请读 https://example.org/p#abc，整理。"), [
    "https://example.org/p",
  ]);
  assert.throws(() => pageLinks("https://example.org/?token=a"));
  assert.equal(outputTitle("CON"), "校园资料");
  const files = new Map([["SEU-Pulse/输出/导师.md", "original"]]);
  const vault = {
    getAbstractFileByPath: (p) => files.has(p),
    createFolder: (p) => files.set(p, true),
    create: (p, s) => files.set(p, s),
  };
  await saveNote(
    vault,
    "导师",
    "# 导师\n## 方向\n![[secret]] <script> [x](file:///xx)",
    [{ title: "官网", url: "https://example.org/" }],
  );
  assert.equal(files.get("SEU-Pulse/输出/导师.md"), "original");
  const note = files.get("SEU-Pulse/输出/导师 (2).md");
  assert.match(note, /## 方向/);
  assert.match(note, /## 来源/);
  assert.doesNotMatch(note, /!\[\[|<script>|\]\(file/);
  assert.doesNotMatch(outputTitle("../../other"), /[/\\]/);
});
test("native Windows, WSL and POSIX path selection", () => {
  const args = ["-X", "utf8", "-m", "seu_pulse.desktop"];
  const cwd = "E:\\东大 资料\\seu-pulse";
  assert.deepEqual(backendCommand(cwd, "Ubuntu", "win32"), {
    cwd,
    command: cwd + "\\.venv\\Scripts\\python.exe",
    args,
  });
  assert.equal(
    backendCommand("E:/东大 资料/seu-pulse", "Ubuntu", "win32").command,
    cwd + "\\.venv\\Scripts\\python.exe",
  );
  const path = "/home/user/my project",
    python = path + "/.venv/bin/python";
  assert.deepEqual(backendCommand(path, "Ubuntu", "win32"), {
    command: "wsl.exe",
    args: ["-d", "Ubuntu", "--cd", path, "--exec", python, ...args],
    cwd: undefined,
  });
  assert.deepEqual(backendCommand(path, "", "linux"), {
    cwd: path,
    command: python,
    args,
  });
  for (const bad of [
    "",
    "relative",
    "E:relative",
    "//host/share",
    "\\\\server\\path",
  ])
    assert.throws(() => backendCommand(bad, "Ubuntu", "win32"));
});
test("Windows drive path rejects relative paths without spawning", async () => {
  const p = new Pulse();
  p.settings = { ...p.settings, root: "E:relative" };
  await assert.rejects(p.call("feed"), /绝对路径/);
  assert.equal(p.children.size, 0);
});

test("offline health check uses draft path and no secret", {
  skip: !process.env.SEU_TEST_ROOT,
}, async () => {
  const p = new Pulse();
  p.app = { secretStorage: { getSecret() { assert.fail("secret access"); } } };
  const result = await p.checkBackend(process.env.SEU_TEST_ROOT, "Ubuntu");
  assert.match(result, /Python 3\./);
  assert.equal(p.settings.root, "");
  assert.equal(p.children.size, 0);
});

test("portable root accepts a quoted folder or marker", () => {
  assert.equal(portableRoot('"D:\\东大 资料\\seu-pulse.json"'), "D:\\东大 资料");
  assert.equal(portableRoot('"D:\\东大 资料"'), "D:\\东大 资料");
});

test("portable backend validates the marker and never takes commands from it",
  { skip: process.platform !== "win32" }, async (t) => {
    const fs = require("node:fs"), path = require("node:path");
    const home = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "东大 连接 "));
    t.after(() => fs.rmSync(home, { recursive: true, force: true }));
    const dir = path.join(home, "Downloads", "SEU-Pulse-lite");
    const marker = path.join(dir, "seu-pulse.json");
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(marker, "{}");
    assert.equal(suggestedRoot(home), dir);
    assert.throws(() => backendCommand(dir, ""), /不兼容/);
    fs.writeFileSync(marker, JSON.stringify({protocol:1,edition:"lite",command:"ignore-me"}));
    const p = new Pulse();
    p.saveData = () => assert.fail("must not persist incomplete runtime");
    await assert.rejects(p.connect(dir, ""), /不完整/);
    assert.equal(p.settings.root, "");
    assert.equal(p.connecting, false);
    for (const name of ["runtime/python.exe","runtime/python311._pth",
                        "runtime/app/seu_pulse/desktop.py","config.toml"]) {
      const file = path.join(dir, name);
      fs.mkdirSync(path.dirname(file), {recursive:true});
      fs.writeFileSync(file, "");
    }
    const cmd = backendCommand(dir, "");
    assert.equal(cmd.command, path.join(dir, "runtime", "python.exe"));
    assert.deepEqual(cmd.args, ["-I", "-B", "-X", "utf8", "-m", "seu_pulse.desktop"]);
  });

test("portable connection checks health before saving and syncing",
  {skip: !process.env.SEU_PORTABLE_TEST}, async () => {
    const p = new Pulse(), events = [];
    const root = process.env.SEU_PORTABLE_TEST;
    const real = p.checkBackend.bind(p);
    p.checkBackend = async (...args) => {
      const status = await real(...args);
      events.push("health");
      return status;
    };
    p.saveData = async data => { assert.equal(data.root, root); events.push("save"); };
    p.repaint = async () => events.push("paint");
    p.sync = async () => events.push("sync");
    await p.connect(root, "");
    assert.deepEqual(events, ["health","save","paint","sync"]);
    assert.equal(p.settings.root, root);
    assert.equal(p.children.size, 0);
  });

test("Windows setup screen waits for a click and explains missing directory",
  { skip: process.platform !== "win32" }, async () => {
    let inbox, input, feedback, connect;
    const p = new Pulse();
    p.app = {workspace:{on(){}, onLayoutReady(){}}};
    p.loadData = async () => ({});
    p.registerView = (type, cb) => { if (type === "seu-pulse") inbox = cb({}); };
    for (const name of ["addCommand","addRibbonIcon","registerEvent","addSettingTab"])
      p[name] = () => {};
    await p.onload();
    inbox.contentEl = {querySelector: () => null};
    const el = {
      createDiv: () => el,
      createEl(tag, opts) {
        const item = {setAttribute(){}, setText(t){this.text=t;}};
        if (tag === "input") input = item;
        if (tag === "button") connect = item;
        if (opts?.attr?.role === "status") feedback=item;
        return item;
      },
    };
    inbox.frame = () => el;
    await inbox.refresh();
    assert.equal(p.children.size, 0);
    input.value = "";
    await connect.onclick();
    assert.match(feedback.text,/完整路径/);
    assert.equal(p.children.size, 0);
  });

test("suggest nested Explorer extraction only for an unambiguous package",
  { skip: process.platform !== "win32" }, (t) => {
    const fs = require("node:fs"), path = require("node:path");
    const home = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "SEU 下载 "));
    t.after(() => fs.rmSync(home, { recursive: true, force: true }));
    for (const variant of ["full", "lite"]) {
      const name = "SEU-Pulse-" + variant;
      const dir = path.join(home, "Downloads", name + "-win-x64-preview", name);
      fs.mkdirSync(dir, {recursive:true});
      fs.writeFileSync(path.join(dir, "seu-pulse.json"), "{}");
      assert.equal(suggestedRoot(home), variant === "full" ? dir : "");
    }
  });

test("portable upgrade preserves data across reconnect and rejects a second import",
  {skip: !process.env.SEU_MIGRATION_TEST}, async t => {
    const fs = require("node:fs"), path = require("node:path");
    const temp = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "升级 验证 "));
    const old = process.env.LOCALAPPDATA;
    process.env.LOCALAPPDATA = temp;
    t.after(() => {
      if (old === undefined) delete process.env.LOCALAPPDATA;
      else process.env.LOCALAPPDATA = old;
      fs.rmSync(temp, {recursive:true, force:true});
    });
    const root = process.env.SEU_MIGRATION_TEST;
    assert.equal(backendCommand(root, "").storage, true);
    const p = new Pulse();
    let saved;
    p.saveData = async data => { saved = data; };
    p.repaint = p.sync = async () => {};
    await assert.rejects(p.connect(root, "", path.join(temp, "missing")));
    assert.equal(saved, undefined);
    await p.connect(root, "", process.env.SEU_TEST_ROOT);
    const key = saved.storageKey;
    assert.match(key, /^[a-f0-9]{32}$/);
    const db = path.join(temp, "SEU-Pulse", key, "data/runtime/seu-pulse.db");
    assert.ok(fs.existsSync(db));
    await p.connect(root, "");
    assert.equal(saved.storageKey, key);
    await assert.rejects(p.connect(root, "", process.env.SEU_TEST_ROOT), /首次/);
    assert.equal(p.children.size, 0);
  });

test("sent questions keep exact multiline text and a separate copy control", async () => {
  const p = new Pulse();
  let chat, question, copied, copy;
  p.app = {workspace:{on(){}, onLayoutReady(){}}};
  p.loadData = async () => ({});
  p.registerView = (type, make) => { if (type === "seu-pulse-chat") chat = make({}); };
  for (const k of ["addCommand","addRibbonIcon","registerEvent","addSettingTab"]) p[k] = () => {};
  await p.onload();
  chat.history = {
    querySelector: () => null,
    createDiv({cls}) {
      assert.equal(cls, "sp-msg sp-me");
      return {
        createDiv({text}) { question = text; },
        createEl(tag, opts) { assert.equal(opts.text, "复制问题"); return copy = {}; },
      };
    },
  };
  const old = Object.getOwnPropertyDescriptor(globalThis,"navigator");
  try {
    Object.defineProperty(globalThis,"navigator",{configurable:true,
      value:{clipboard:{writeText:async text => { copied = text; }}}});
    chat.bubble("2026年暑期\n校内截止？", true);
    assert.equal(copy.className, "sp-copy");
    await copy.onclick();
    assert.equal(copied, "2026年暑期\n校内截止？");
    assert.equal(copied, question);
  } finally {
    if (old) Object.defineProperty(globalThis,"navigator",old);
    else delete globalThis.navigator;
  }
});

test("assistant tables preserve multiline cells, citations and surrounding prose", () => {
  function element(tag, opts) {
    return {
      tag, children: [], text: opts?.text, cls: opts?.cls,
      empty() { this.children = []; },
      setAttribute() {},
      createDiv(o) { return this.createEl("div", o); },
      createEl(type, o) {
        const child = element(type, o);
        this.children.push(child);
        return child;
      },
      appendText(text) { this.children.push({tag:"text", text}); }
    };
  }
  const host = element("div");
  const {displayAnswer} = require("./main.js");
  displayAnswer(host, [
    "暑期项目", "| 项目 | 时间 | 校内报名截止 | 关键条件 |", "|---|:---:|---:|---|",
    "| 牛津 | 7 月 | **2027-03-05** | 语言\\|法律<br>条件 [2] |",
    "| UBC | 4 周 | **2027-02-22** | <img src=x> [3] |",
    "后续说明", "名称 | 截止", "---|---", "第二张表 | 未核实"
  ].join("\r\n"));
  const [intro, box, tail, second] = host.children;
  assert.equal(box.cls, "sp-table-wrap");
  assert.equal(box.children[0].tag, "table");
  const [head, body] = box.children[0].children;
  assert.equal(head.children[0].children.length, 4);
  assert.equal(body.children.length, 2);
  const cells = body.children[0].children;
  assert.equal(cells[2].cls, "sp-end");
  assert.equal(cells[2].children[0].tag, "strong");
  assert.equal(cells[2].children[0].text, "2027-03-05");
  assert.equal(cells[3].children[0].text, "语言|法律");
  assert.equal(cells[3].children[1].tag, "br");
  assert.equal(cells[3].children[2].text, "条件 [2]");
  assert.equal(body.children[1].children[3].children[0].tag, "text");
  assert.equal(tail.children[0].text, "后续说明");
  assert.equal(second.children[0].tag, "table");
  displayAnswer(host, "A | B\n普通文字\n~~~\n|A|B|\n|---|---|\n~~~");
  assert.ok(host.children.every(x => x.cls !== "sp-table-wrap"));
});

test("model keys are isolated by API address", () => {
  const {modelTarget} = require("./main.js");
  const first = modelTarget("https://example.org/v1/","model-1");
  assert.equal(first.id, modelTarget("https://example.org/v1","model-2").id);
  assert.notEqual(first.id, modelTarget("https://other.example.org/v1","model-1").id);
  assert.equal(modelTarget("https://api.deepseek.com","deepseek-flash").id,"seu-pulse-deepseek");
  for (const url of ["http://example.org","https://user@example.org","https://example.org/?key=x"])
    assert.throws(() => modelTarget(url,"test"));
});
