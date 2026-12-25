// Apply the saved theme before the first paint (no flash). Kept in sync with src/lib/theme.ts.
// A file of its own, so that the site can forbid scripts written inside the page.
(function () {
  var p = localStorage.getItem("nexus.thread.theme") || "dark";
  var dark = p === "dark" || (p === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();
