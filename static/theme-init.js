"use strict";
(function () {
  var VALID = { system: 1, light: 1, dark: 1 };
  var saved = null;
  try { saved = localStorage.getItem("docops.theme"); } catch (e) {}
  var root = document.documentElement;
  var initial = (saved && VALID[saved]) ? saved : (root.getAttribute("data-server-theme") || "system");
  if (!VALID[initial]) initial = "system";
  root.setAttribute("data-theme", initial);
  var meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute("content", initial === "system" ? "light dark" : initial);
})();
