// Keeps the page scrolled to the bottom while new output arrives,
// unless the user has scrolled up to read something.
export default {
  template: `<div><slot></slot></div>`,
  mounted() {
    this.atBottom = true;
    this.onScroll = () => {
      const root = document.scrollingElement || document.documentElement;
      this.atBottom = root.scrollHeight - root.scrollTop - root.clientHeight < 40;
    };
    window.addEventListener("scroll", this.onScroll, { passive: true });
    this.follow = () => {
      if (this.atBottom) this.scrollToBottom();
    };
    this.mutationObserver = new MutationObserver(this.follow);
    this.mutationObserver.observe(this.$el, { childList: true, subtree: true, characterData: true });
    this.resizeObserver = new ResizeObserver(this.follow);
    this.resizeObserver.observe(this.$el);
    this.scrollToBottom();
  },
  beforeUnmount() {
    window.removeEventListener("scroll", this.onScroll);
    this.mutationObserver?.disconnect();
    this.resizeObserver?.disconnect();
  },
  methods: {
    scrollToBottom() {
      const root = document.scrollingElement || document.documentElement;
      root.scrollTop = root.scrollHeight;
      this.atBottom = true;
    },
  },
};
