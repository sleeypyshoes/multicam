"use strict";
// The theme chosen on this screen. Loaded in the head, so the page never shows in another theme first.
// Inside the PiPrompter the prompter's theme is used instead: {type: "multicam-host", theme: "blue"}.
const Theme = {
  KEY: "multicam.theme",
  NAMES: [["midnight", "Midnight"], ["purple", "Purple"], ["dark", "Dark"], ["blue", "Blue"], ["light", "Light"]],
  host: "",
  known(name) { return this.NAMES.some(([n]) => n === name); },
  saved() { try { return localStorage.getItem(this.KEY); } catch { return null; } },
  current() { return this.host || (this.known(this.saved()) ? this.saved() : this.NAMES[0][0]); },
  show() {
    document.documentElement.dataset.ggTheme = this.current();
    const bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.content = getComputedStyle(document.documentElement).getPropertyValue("--gg-bg").trim() || bar.content;
  },
  choose(name) { try { localStorage.setItem(this.KEY, name); } catch { /* private window: until it is closed */ } this.show(); },
  follow(name) { this.host = this.known(name) ? name : ""; this.show(); },
};
Theme.show();
