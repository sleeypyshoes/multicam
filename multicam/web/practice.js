"use strict";
// Whether this page is the practice (/practice/, see practice.py). In the head, before anything reads what this screen
// remembers: the practice starts with no monitoring tools on, and what is changed in it is forgotten.
const PRACTICE = location.pathname.startsWith("/practice/");
const BASE = PRACTICE ? "/practice" : "";      // in front of every address the page asks for
if (PRACTICE) {
  const mine = new Map([["multicam.tools", null], ["multicam.clean", null]]), real = Storage.prototype.getItem;
  Storage.prototype.getItem = function (key) { return mine.has(key) ? mine.get(key) : real.call(this, key); };
  Storage.prototype.setItem = (key, value) => { mine.set(key, String(value)); };
  Storage.prototype.removeItem = (key) => { mine.set(key, null); };
}
