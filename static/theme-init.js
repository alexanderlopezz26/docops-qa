"use strict";
(function () {
  var VALID = { system: 1, light: 1, dark: 1 };
  var saved = null;
  try { saved = localStorage.getItem("docops.theme"); } catch (e) {}
  var root = document.documentElement;
  var serverMeta = document.querySelector('meta[name="docops-theme"]');
  var serverTheme = serverMeta ? serverMeta.getAttribute("content") : "system";
  var initial = (saved && VALID[saved]) ? saved : (VALID[serverTheme] ? serverTheme : "system");
  root.setAttribute("data-theme", initial);
  var meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute("content", initial === "system" ? "light dark" : initial);
})();
