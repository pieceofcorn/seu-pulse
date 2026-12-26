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
  await chat.reply("我想修改兴趣");
  assert.deepEqual(
    calls.map((x) => x[0]),
    ["chat"],
  );
  assert.equal(calls[0][1].shareProfile, false);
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
  assert.equal(calls.at(-1)[1].history.length, 1);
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
