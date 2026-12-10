// The input editor of the console, built on the CodeMirror bundle shipped with NiceGUI.
//
// Key bindings follow qtconsole:
//   Enter        execute if the cursor is at the end (or the input is a single line) and the code is complete
//   Shift+Enter  execute
//   Ctrl+Enter   insert a new line
//   Tab          complete (or indent at the start of a line)
//   Shift+Tab    show the documentation of the object under the cursor
//   Up / Down    navigate the history (on the first / last line)
//   Ctrl+C       interrupt the kernel (if nothing is selected)
//   Ctrl+L       clear the console
//   Ctrl+.       restart the kernel
import * as CM from "nicegui-codemirror";

// --- offsets: the Jupyter protocol counts unicode code points, JavaScript counts UTF-16 units ---
const SURROGATE = /[\uD800-\uDFFF]/;
function toCodePoints(text, offset) {
  return SURROGATE.test(text) ? Array.from(text.slice(0, offset)).length : offset;
}
function toUtf16(text, codePoints) {
  if (!SURROGATE.test(text)) return codePoints;
  let offset = 0;
  for (let i = 0; i < codePoints && offset < text.length; i++) offset += text.codePointAt(offset) > 0xffff ? 2 : 1;
  return offset;
}

function commonPrefix(strings) {
  if (!strings.length) return "";
  let prefix = strings[0];
  for (const s of strings) {
    let i = 0;
    while (i < prefix.length && i < s.length && prefix[i] === s[i]) i++;
    prefix = prefix.slice(0, i);
    if (!prefix) break;
  }
  return prefix;
}

// --- completion popup ---
const MAX_ITEMS = 300;
const TYPE_LABELS = {
  function: "f",
  class: "c",
  module: "m",
  keyword: "k",
  instance: "v",
  statement: "v",
  param: "p",
  property: "p",
  path: "/",
  magic: "%",
};
const setCompletion = CM.StateEffect.define();
const selectCompletion = CM.StateEffect.define();

function filterItems(items, typed) {
  if (!typed) return items;
  const exact = items.filter((item) => item.text.startsWith(typed));
  if (exact.length) return exact;
  const lower = typed.toLowerCase();
  return items.filter((item) => item.text.toLowerCase().startsWith(lower));
}

const completionField = CM.StateField.define({
  create: () => null,
  update(value, tr) {
    for (const effect of tr.effects) {
      if (effect.is(setCompletion)) return effect.value;
      if (effect.is(selectCompletion) && value) value = { ...value, selected: effect.value };
    }
    if (!value || !(tr.docChanged || tr.selection)) return value;
    const range = tr.state.selection.main;
    const from = tr.changes.mapPos(value.from, -1);
    if (!range.empty || range.head < from) return null;
    const typed = tr.state.sliceDoc(from, range.head);
    if (/[\s()[\]{},;=+*<>!&|^'"`#@]/.test(typed)) return null;
    const filtered = filterItems(value.items, typed);
    if (!filtered.length) return null;
    return { ...value, from, typed, filtered, selected: 0 };
  },
  provide: (field) =>
    CM.showTooltip.from(field, (value) =>
      value ? { pos: value.from, above: false, create: createCompletionView } : null,
    ),
});

function createCompletionView(view) {
  const dom = document.createElement("div");
  dom.className = "nc-completion";
  const list = document.createElement("ul");
  dom.appendChild(list);
  let shown = null;
  const render = (value) => {
    if (!value || value === shown) return;
    if (!shown || shown.filtered !== value.filtered) {
      list.textContent = "";
      const count = Math.min(value.filtered.length, MAX_ITEMS);
      for (let i = 0; i < count; i++) {
        const item = value.filtered[i];
        const li = document.createElement("li");
        li.dataset.index = i;
        const type = document.createElement("span");
        type.className = `nc-c-type nc-c-type-${item.type || "none"}`;
        type.textContent = TYPE_LABELS[item.type] || "·";
        const label = document.createElement("span");
        label.className = "nc-c-label";
        const typed = value.typed || "";
        if (typed && item.text.startsWith(typed)) {
          const strong = document.createElement("b");
          strong.textContent = typed;
          label.append(strong, item.text.slice(typed.length));
        } else {
          label.textContent = item.text;
        }
        li.append(type, label);
        if (item.signature) {
          const sig = document.createElement("span");
          sig.className = "nc-c-sig";
          sig.textContent = item.signature;
          li.append(sig);
        }
        list.appendChild(li);
      }
    } else {
      list.children[shown.selected]?.classList.remove("nc-selected");
    }
    const li = list.children[value.selected];
    if (li) {
      li.classList.add("nc-selected");
      if (li.offsetTop < list.scrollTop) list.scrollTop = li.offsetTop;
      else if (li.offsetTop + li.offsetHeight > list.scrollTop + list.clientHeight)
        list.scrollTop = li.offsetTop + li.offsetHeight - list.clientHeight;
    }
    shown = value;
  };
  list.addEventListener("mousedown", (event) => {
    const li = event.target.closest("li");
    if (!li) return;
    event.preventDefault();
    acceptCompletion(view, Number(li.dataset.index));
  });
  render(view.state.field(completionField));
  return { dom, update: (update) => render(update.state.field(completionField)) };
}

function acceptCompletion(view, index) {
  const value = view.state.field(completionField, false);
  if (!value) return false;
  const item = value.filtered[index ?? value.selected];
  if (!item) return false;
  const head = view.state.selection.main.head;
  view.dispatch({
    changes: { from: value.from, to: head, insert: item.text },
    selection: { anchor: value.from + item.text.length },
    effects: setCompletion.of(null),
    userEvent: "input.complete",
  });
  return true;
}

function moveCompletion(view, delta) {
  const value = view.state.field(completionField, false);
  if (!value) return false;
  const count = Math.min(value.filtered.length, MAX_ITEMS);
  let selected = value.selected + delta;
  if (Math.abs(delta) === 1) selected = (selected + count) % count;
  else selected = Math.max(0, Math.min(count - 1, selected));
  view.dispatch({ effects: selectCompletion.of(selected) });
  return true;
}

const completionKeymap = [
  { key: "ArrowDown", run: (view) => moveCompletion(view, 1) },
  { key: "ArrowUp", run: (view) => moveCompletion(view, -1) },
  { key: "PageDown", run: (view) => moveCompletion(view, 10) },
  { key: "PageUp", run: (view) => moveCompletion(view, -10) },
  { key: "Enter", run: (view) => acceptCompletion(view) },
  { key: "Tab", run: (view) => acceptCompletion(view) },
  {
    key: "Escape",
    run: (view) => {
      if (!view.state.field(completionField, false)) return false;
      view.dispatch({ effects: setCompletion.of(null) });
      return true;
    },
  },
];

// --- documentation tooltip (call tip) ---
const setInspect = CM.StateEffect.define();

const inspectField = CM.StateField.define({
  create: () => null,
  update(value, tr) {
    for (const effect of tr.effects) if (effect.is(setInspect)) return effect.value;
    if (!value || !(tr.docChanged || tr.selection)) return value;
    const pos = tr.changes.mapPos(value.pos);
    const head = tr.state.selection.main.head;
    const doc = tr.state.doc;
    if (head < pos || doc.lineAt(head).number !== doc.lineAt(Math.min(pos, doc.length)).number) return null;
    if (!value.callTip && tr.docChanged) return null;
    return { ...value, pos };
  },
  provide: (field) =>
    CM.showTooltip.from(field, (value) => (value ? { pos: value.pos, above: true, create: createInspectView } : null)),
});

function createInspectView(view) {
  const dom = document.createElement("div");
  dom.className = "nc-inspect";
  let shown = null;
  const render = (value) => {
    if (!value || (shown && shown.html === value.html)) return;
    dom.innerHTML = value.html;
    shown = value;
  };
  render(view.state.field(inspectField));
  return { dom, update: (update) => render(update.state.field(inspectField)) };
}

const historyNavigation = CM.Annotation.define();
const ownEdit = CM.Annotation.define();

export default {
  template: `<div class="nc-editor"></div>`,
  props: {
    history: Array,
    placeholder: String,
  },
  data() {
    return { busy: false };
  },
  mounted() {
    this.entries = [...(this.history || [])];
    this.navIndex = null;
    this.navPrefix = "";
    this.navDraft = "";
    this.requests = new Map();
    this.requestCounter = 0;
    this.enterPos = null; // end of the code whose is_complete answer is awaited
    this.queuedEnters = []; // positions of Enters pressed in the meantime
    this.language = new CM.Compartment();
    this.theme = new CM.Compartment();
    this.isDark = document.body.classList.contains("body--dark");

    const keymap = [
      { key: "Enter", run: (view) => this.onEnter(view) },
      { key: "Shift-Enter", run: (view) => this.execute(view) },
      { key: "Mod-Enter", run: CM.insertNewlineAndIndent },
      { key: "Tab", run: (view) => this.onTab(view) },
      { key: "Shift-Tab", run: (view) => this.onShiftTab(view) },
      { key: "Ctrl-Space", run: (view) => (this.requestCompletion(view), true) },
      { key: "ArrowUp", run: (view) => this.historyPrevious(view) },
      { key: "ArrowDown", run: (view) => this.historyNext(view) },
      { key: "Escape", run: (view) => this.closePopups(view) },
      { key: "Ctrl-c", run: (view) => this.onCtrlC(view) },
      { key: "Ctrl-l", run: () => (this.$emit("clear"), true) },
      { key: "Ctrl-.", run: () => (this.$emit("restart"), true) },
    ];

    this.view = new CM.EditorView({
      parent: this.$el,
      state: CM.EditorState.create({
        doc: "",
        extensions: [
          CM.history(),
          CM.drawSelection(),
          CM.dropCursor(),
          CM.EditorState.allowMultipleSelections.of(true),
          CM.indentOnInput(),
          CM.bracketMatching(),
          CM.highlightSpecialChars(),
          CM.rectangularSelection(),
          CM.EditorState.tabSize.of(4),
          CM.indentUnit.of("    "),
          CM.placeholder(this.placeholder || ""),
          CM.EditorView.lineWrapping, // like the executed code above
          CM.tooltips({ parent: document.body }),
          this.language.of([]),
          this.theme.of(this.themeExtension()),
          completionField,
          inspectField,
          CM.Prec.highest(CM.keymap.of(completionKeymap)),
          CM.Prec.high(CM.keymap.of(keymap)),
          CM.keymap.of([...CM.defaultKeymap, ...CM.historyKeymap]),
          CM.EditorView.updateListener.of((update) => this.onUpdate(update)),
        ],
      }),
    });

    const python = CM.languages.find((language) => language.name === "Python");
    python?.load().then((support) => this.view.dispatch({ effects: this.language.reconfigure(support) }));

    // follow Quasar's dark mode
    this.darkObserver = new MutationObserver(() => this.updateTheme());
    this.darkObserver.observe(document.body, { attributes: true, attributeFilter: ["class"] });

    // typing anywhere on the page goes to the editor; Ctrl+C without a selection interrupts
    this.onDocumentKeydown = (event) => {
      if (event.defaultPrevented || event.altKey || event.metaKey) return;
      const target = event.target;
      if (target?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName || "")) return;
      if (event.ctrlKey) {
        if (event.key === "c" && (window.getSelection()?.isCollapsed ?? true)) {
          event.preventDefault();
          this.$emit("interrupt");
        }
        return;
      }
      if (event.key.length === 1) this.view.focus();
    };
    document.addEventListener("keydown", this.onDocumentKeydown);
    this.view.focus();
  },
  beforeUnmount() {
    document.removeEventListener("keydown", this.onDocumentKeydown);
    this.darkObserver?.disconnect();
    this.view?.destroy();
  },
  methods: {
    themeExtension() {
      return document.body.classList.contains("body--dark")
        ? [CM.syntaxHighlighting(CM.oneDarkHighlightStyle), CM.EditorView.darkTheme.of(true)]
        : [CM.syntaxHighlighting(CM.defaultHighlightStyle, { fallback: true })];
    },
    updateTheme() {
      const dark = document.body.classList.contains("body--dark");
      if (dark === this.isDark) return;
      this.isDark = dark;
      this.view.dispatch({ effects: this.theme.reconfigure(this.themeExtension()) });
    },

    // --- communication with Python ---
    request(kind, payload) {
      const id = ++this.requestCounter;
      return new Promise((resolve) => {
        this.requests.set(id, resolve);
        this.$emit("request", { id, kind, ...payload });
        setTimeout(() => this.resolveRequest(id, null), 15000);
      });
    },
    resolveRequest(id, result) {
      const resolve = this.requests.get(id);
      if (!resolve) return;
      this.requests.delete(id);
      resolve(result);
    },

    // --- public methods called from Python ---
    focus() {
      this.view.focus();
    },
    setValue(text) {
      this.view.dispatch({
        changes: { from: 0, to: this.view.state.doc.length, insert: text },
        selection: { anchor: text.length },
      });
      this.view.focus();
    },
    getValue() {
      return this.view.state.doc.toString();
    },
    setHistory(entries) {
      this.entries = [...entries];
      this.navIndex = null;
    },
    addHistory(code) {
      if (this.entries[this.entries.length - 1] !== code) this.entries.push(code);
    },

    // --- execution ---
    execute(view) {
      return this.executeCode(view, view.state.doc.length);
    },
    // Execute the code before `end`; text after it (typed after Enter was pressed) stays in the editor.
    executeCode(view, end) {
      const code = view.state.sliceDoc(0, end);
      if (!code.trim()) return true;
      this.$emit("execute", { code });
      this.addHistory(code);
      this.navIndex = null;
      view.dispatch({
        changes: { from: 0, to: end },
        selection: { anchor: view.state.doc.length - end },
        effects: [setCompletion.of(null), setInspect.of(null)],
        annotations: ownEdit.of(true),
      });
      return true;
    },
    // Enter asks the kernel whether the code is complete. Keys typed before the
    // answer arrives are kept (type-ahead): further Enters are queued at the
    // position they were pressed, and text after them stays in the editor.
    onEnter(view) {
      const state = view.state;
      const range = state.selection.main;
      const atEnd = !state.sliceDoc(range.to).trim();
      if (!atEnd && state.doc.lines > 1) return CM.insertNewlineAndIndent(view);
      const pos = atEnd ? state.doc.length : range.head;
      if (this.enterPos != null) this.queuedEnters.push(pos);
      else this.processEnter(view, pos);
      return true;
    },
    processEnter(view, pos) {
      const code = view.state.sliceDoc(0, pos);
      if (!code.trim()) return this.nextEnter(view);
      this.enterPos = pos;
      this.request("is_complete", { code }).then((result) => {
        const end = this.enterPos;
        this.enterPos = null;
        if (end == null || view.state.sliceDoc(0, end) !== code) {
          this.queuedEnters = []; // edited in the meantime
          return;
        }
        const typedAhead = view.state.sliceDoc(end);
        if (result?.status === "incomplete") {
          const insert = "\n" + (result.indent || "");
          view.dispatch({
            changes: { from: end, insert },
            ...(typedAhead ? {} : { selection: { anchor: end + insert.length } }),
            annotations: ownEdit.of(true),
            scrollIntoView: true,
          });
        } else {
          this.executeCode(view, end);
        }
        this.nextEnter(view);
      });
      return true;
    },
    nextEnter(view) {
      const pos = this.queuedEnters.shift();
      if (pos != null) this.processEnter(view, pos);
      return true;
    },
    mapEnterPositions(update) {
      if (this.enterPos == null && !this.queuedEnters.length) return;
      for (const tr of update.transactions) {
        if (!tr.docChanged) continue;
        // our own insertions go before a pending Enter, text typed at it goes after
        const assoc = tr.annotation(ownEdit) ? 1 : -1;
        if (this.enterPos != null) this.enterPos = tr.changes.mapPos(this.enterPos, -1);
        this.queuedEnters = this.queuedEnters.map((pos) => tr.changes.mapPos(pos, assoc));
      }
    },

    // --- completion and documentation ---
    onTab(view) {
      const range = view.state.selection.main;
      if (!range.empty) return CM.indentMore(view);
      const line = view.state.doc.lineAt(range.head);
      const before = view.state.sliceDoc(line.from, range.head);
      if (!before.trim()) {
        const spaces = " ".repeat(4 - (before.length % 4));
        view.dispatch(view.state.replaceSelection(spaces));
        return true;
      }
      this.requestCompletion(view);
      return true;
    },
    onShiftTab(view) {
      const range = view.state.selection.main;
      const line = view.state.doc.lineAt(range.head);
      if (!range.empty || !view.state.sliceDoc(line.from, range.head).trim()) return CM.indentLess(view);
      this.requestInspect(view, false);
      return true;
    },
    async requestCompletion(view) {
      const code = view.state.doc.toString();
      const pos = view.state.selection.main.head;
      const result = await this.request("complete", { code, cursor: toCodePoints(code, pos) });
      if (!result || !result.items.length) return;
      if (view.state.doc.toString() !== code || view.state.selection.main.head !== pos) return;
      const from = Math.min(toUtf16(code, result.start), pos);
      const items = result.items;
      const typed = code.slice(from, pos);
      if (items.length === 1) {
        const text = items[0].text;
        view.dispatch({
          changes: { from, to: pos, insert: text },
          selection: { anchor: from + text.length },
          userEvent: "input.complete",
        });
        return;
      }
      const prefix = commonPrefix(items.map((item) => item.text));
      let current = typed;
      if (prefix.length > typed.length && prefix.startsWith(typed)) {
        view.dispatch({
          changes: { from, to: pos, insert: prefix },
          selection: { anchor: from + prefix.length },
          userEvent: "input.complete",
        });
        current = prefix;
      }
      view.dispatch({
        effects: setCompletion.of({ from, items, typed: current, filtered: filterItems(items, current), selected: 0 }),
      });
    },
    async requestInspect(view, callTip) {
      const code = view.state.doc.toString();
      const pos = view.state.selection.main.head;
      const result = await this.request("inspect", { code, cursor: toCodePoints(code, pos), call_tip: callTip });
      if (!result?.html) return;
      if (view.state.selection.main.head < pos || view.state.sliceDoc(0, pos) !== code.slice(0, pos)) return;
      view.dispatch({ effects: setInspect.of({ pos, html: result.html, callTip }) });
    },
    closePopups(view) {
      const open = view.state.field(completionField, false) || view.state.field(inspectField, false);
      if (!open) return false;
      view.dispatch({ effects: [setCompletion.of(null), setInspect.of(null)] });
      return true;
    },
    onCtrlC(view) {
      if (!view.state.selection.main.empty) return false; // copy
      this.$emit("interrupt");
      return true;
    },

    // --- history ---
    // Whether a history entry is shown and the cursor has not been moved since.
    browsing(range) {
      return this.navIndex !== null && range.head === this.navCursor;
    },
    // Whether the cursor is on the same visual row as `pos` (lines can be wrapped).
    onSameRow(view, range, pos) {
      const cursor = view.coordsAtPos(range.head, range.assoc < 0 ? -1 : 1);
      const target = view.coordsAtPos(pos, pos === 0 ? 1 : -1);
      if (!cursor || !target) {
        const doc = view.state.doc;
        return doc.lineAt(range.head).number === doc.lineAt(pos).number;
      }
      return Math.abs(cursor.top - target.top) < 3;
    },
    historyPrevious(view) {
      const state = view.state;
      const range = state.selection.main;
      if (!range.empty || !(this.browsing(range) || this.onSameRow(view, range, 0))) return false;
      const current = state.doc.toString();
      if (this.navIndex === null) {
        this.navDraft = current;
        this.navPrefix = state.doc.lines === 1 ? current.slice(0, range.head) : "";
        this.navIndex = this.entries.length;
      }
      for (let i = this.navIndex - 1; i >= 0; i--) {
        const entry = this.entries[i];
        if (entry !== current && entry.startsWith(this.navPrefix)) {
          this.navIndex = i;
          this.showHistoryEntry(view, entry, true);
          return true;
        }
      }
      return true;
    },
    historyNext(view) {
      const state = view.state;
      const range = state.selection.main;
      if (this.navIndex === null) return false;
      if (!range.empty || !(this.browsing(range) || this.onSameRow(view, range, state.doc.length))) {
        return false;
      }
      const current = state.doc.toString();
      for (let i = this.navIndex + 1; i < this.entries.length; i++) {
        const entry = this.entries[i];
        if (entry !== current && entry.startsWith(this.navPrefix)) {
          this.navIndex = i;
          this.showHistoryEntry(view, entry, false);
          return true;
        }
      }
      this.navIndex = null;
      this.showHistoryEntry(view, this.navDraft, false);
      return true;
    },
    showHistoryEntry(view, text, cursorOnFirstLine) {
      const firstLineEnd = text.indexOf("\n") < 0 ? text.length : text.indexOf("\n");
      this.navCursor = cursorOnFirstLine ? firstLineEnd : text.length;
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: text },
        selection: { anchor: this.navCursor },
        effects: [setCompletion.of(null), setInspect.of(null)],
        annotations: historyNavigation.of(true),
        scrollIntoView: true,
      });
    },

    onUpdate(update) {
      if (!update.docChanged) return;
      this.mapEnterPositions(update);
      const fromHistory = update.transactions.some((tr) => tr.annotation(historyNavigation));
      if (!fromHistory) this.navIndex = null;
      // show a call tip when an opening parenthesis is typed
      for (const tr of update.transactions) {
        if (!tr.isUserEvent("input.type")) continue;
        tr.changes.iterChanges((fromA, toA, fromB, toB, inserted) => {
          if (inserted.toString() === "(" && toB === update.state.selection.main.head) {
            setTimeout(() => this.requestInspect(this.view, true), 0);
          }
        });
      }
    },
  },
};
