// Renders HTML output like Jupyter does: unlike innerHTML, <script> tags are executed.
// Scripts run in document order; external scripts are awaited before the next script runs.
// The `javascript` prop runs code (application/javascript outputs) with `element` bound to this element.
export default {
  template: `<div></div>`,
  props: {
    content: String,
    javascript: String,
  },
  mounted() {
    this.render();
  },
  updated() {
    this.render();
  },
  methods: {
    async render() {
      if (this.content === this.shownContent && this.javascript === this.shownJavascript) return;
      this.shownContent = this.content;
      this.shownJavascript = this.javascript;
      const element = this.$el;
      element.innerHTML = this.content || "";
      for (const old of Array.from(element.querySelectorAll("script"))) {
        if (!element.contains(old)) continue;
        const script = document.createElement("script");
        for (const attribute of old.attributes) script.setAttribute(attribute.name, attribute.value);
        if (old.src) {
          script.async = false;
          const loaded = new Promise((resolve) => (script.onload = script.onerror = resolve));
          old.replaceWith(script);
          await loaded;
        } else {
          script.textContent = old.textContent;
          old.replaceWith(script);
        }
      }
      if (this.javascript) {
        window.__niceconsoleElement = element;
        const script = document.createElement("script");
        script.textContent = `(function (element) {\n${this.javascript}\n}).call(element, window.__niceconsoleElement);`;
        element.appendChild(script);
        delete window.__niceconsoleElement;
      }
    },
  },
};
