// The outputs of a cell, scrolled when they are taller than their maximum height.
//
// While text output (stdout/stderr, tracebacks: rows marked "nc-follow") grows,
// the bottom is kept in view like in a terminal, unless the user has scrolled
// up to read something. Rich output (tables, figures) is shown from its top.
// The parent gets a "data-more" attribute while there is more output below,
// which the CSS uses to fade out the bottom edge.
export default {
  template: `<div><slot></slot></div>`,
  mounted() {
    this.atBottom = true;
    this.onScroll = () => {
      this.atBottom = this.distanceToBottom() < 8;
      this.updateIndicator();
    };
    this.$el.addEventListener("scroll", this.onScroll, { passive: true });
    this.onChange = () => {
      if (this.atBottom && this.$el.lastElementChild?.classList.contains("nc-follow")) {
        this.$el.scrollTop = this.$el.scrollHeight;
      }
      this.updateIndicator();
    };
    this.mutationObserver = new MutationObserver(this.onChange);
    this.mutationObserver.observe(this.$el, { childList: true, subtree: true, characterData: true });
    // the maximum height changes with the output mode, images change size when loaded
    this.resizeObserver = new ResizeObserver(this.onChange);
    this.resizeObserver.observe(this.$el);
    this.onChange();
  },
  beforeUnmount() {
    this.$el.removeEventListener("scroll", this.onScroll);
    this.mutationObserver?.disconnect();
    this.resizeObserver?.disconnect();
  },
  methods: {
    distanceToBottom() {
      const el = this.$el;
      return el.scrollHeight - el.scrollTop - el.clientHeight;
    },
    updateIndicator() {
      const parent = this.$el.parentElement;
      if (!parent) return;
      if (this.distanceToBottom() > 1) parent.dataset.more = "";
      else delete parent.dataset.more;
    },
  },
};
