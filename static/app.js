document.addEventListener("DOMContentLoaded", function () {
  var selectors = document.querySelectorAll("select[data-autosubmit]");
  for (var i = 0; i < selectors.length; i++) {
    selectors[i].addEventListener("change", function (event) {
      if (event.target.form) {
        event.target.form.submit();
      }
    });
  }

  // Interactive bounding-box highlighting on PDF page previews.
  function clearHighlights() {
    var layers = document.querySelectorAll(".bbox-layer");
    for (var l = 0; l < layers.length; l++) {
      layers[l].textContent = "";
    }
  }

  function showBBox(pageNum, bboxStr, labelText) {
    if (!pageNum || !bboxStr) {
      return;
    }
    var parts = bboxStr.split(",").map(Number);
    if (parts.length !== 4 || parts.some(isNaN)) {
      return;
    }
    clearHighlights();
    var stage = document.querySelector('.preview-stage[data-preview-page="' + pageNum + '"]');
    if (!stage) {
      return;
    }
    var layer = stage.querySelector(".bbox-layer");
    if (!layer) {
      return;
    }
    var box = document.createElement("div");
    box.className = "bbox-highlight";
    box.style.left = (parts[0] * 100) + "%";
    box.style.top = (parts[1] * 100) + "%";
    box.style.width = Math.max(2, (parts[2] - parts[0]) * 100) + "%";
    box.style.height = Math.max(1.5, (parts[3] - parts[1]) * 100) + "%";
    if (labelText) {
      box.setAttribute("data-label", labelText);
    }
    layer.appendChild(box);
    var figure = document.getElementById("source-page-" + pageNum);
    if (figure && typeof figure.scrollIntoView === "function") {
      figure.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  document.addEventListener("click", function (event) {
    var btn = event.target.closest(".bbox-trigger, .evidence-locate");
    if (btn) {
      var ev = btn.closest(".evidence[data-bbox]");
      if (ev) {
        showBBox(ev.getAttribute("data-evidence-page"), ev.getAttribute("data-bbox"), ev.getAttribute("data-field-label"));
      }
      return;
    }
    var stage = event.target.closest(".preview-stage");
    if (stage) {
      stage.classList.toggle("is-zoomed");
    }
  });

  // Bidirectional highlight: focusing a field input locates its PDF bounding box automatically.
  document.addEventListener("focusin", function (event) {
    var field = event.target.closest("input, textarea, select");
    if (!field) {
      return;
    }
    var container = field.closest(".field-card, .field-row, .field, tr, fieldset");
    if (!container) {
      return;
    }
    var ev = container.querySelector(".evidence[data-bbox]");
    if (ev) {
      showBBox(ev.getAttribute("data-evidence-page"), ev.getAttribute("data-bbox"), ev.getAttribute("data-field-label"));
    }
  });

  // Reviewer keyboard shortcuts: Alt+J / Alt+K navigate issue fields, Ctrl+Enter submits active form.
  document.addEventListener("keydown", function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      var activeForm = document.activeElement && document.activeElement.form;
      if (activeForm) {
        event.preventDefault();
        if (typeof activeForm.requestSubmit === "function") {
          activeForm.requestSubmit();
        } else {
          activeForm.submit();
        }
      }
      return;
    }
    if (event.altKey && (event.key === "j" || event.key === "k" || event.key === "J" || event.key === "K")) {
      var targets = Array.prototype.slice.call(
        document.querySelectorAll(".field-card input, .field-row input, .review-form input, .review-form textarea")
      ).filter(function (el) { return !el.disabled && el.type !== "hidden"; });
      if (!targets.length) {
        return;
      }
      event.preventDefault();
      var idx = targets.indexOf(document.activeElement);
      var step = (event.key === "j" || event.key === "J") ? 1 : -1;
      var next = targets[(idx + step + targets.length) % targets.length];
      next.focus();
      next.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  });

  // Polite status polling for in-progress batch uploads.
  var batchCard = document.querySelector("[data-batch-poll]");
  if (batchCard && batchCard.getAttribute("data-batch-poll")) {
    var pollUrl = batchCard.getAttribute("data-batch-poll");
    var pollTimer = window.setInterval(function () {
      fetch(pollUrl, { credentials: "same-origin" })
        .then(function (resp) { return resp.ok ? resp.json() : null; })
        .then(function (data) {
          if (!data) {
            return;
          }
          var chip = document.getElementById("batch-progress-chip");
          if (chip) {
            chip.textContent = data.processed_files + " / " + data.total_files;
          }
          if (data.status !== "queued" && data.status !== "processing") {
            window.clearInterval(pollTimer);
            window.location.reload();
          }
        })
        .catch(function () {});
    }, 1500);
  }

  // Mobile split-pane switcher for document review (< 900px).
  var reviewGrid = document.querySelector("[data-review-grid]");
  if (reviewGrid) {
    var paneTabs = document.querySelectorAll("[data-pane-tab]");
    for (var p = 0; p < paneTabs.length; p++) {
      paneTabs[p].addEventListener("click", function (ev) {
        var target = ev.currentTarget.getAttribute("data-pane-tab") || "source";
        reviewGrid.setAttribute("data-active-pane", target);
        for (var t = 0; t < paneTabs.length; t++) {
          paneTabs[t].setAttribute("aria-selected", String(paneTabs[t] === ev.currentTarget));
        }
      });
    }
  }

  // Drag & drop PDF dropzone + loading state on form submit.
  var dropzones = document.querySelectorAll("[data-dropzone]");
  for (var d = 0; d < dropzones.length; d++) {
    (function (zone) {
      var input = zone.querySelector("input[type='file']");
      var label = zone.querySelector("[data-dropzone-label]");
      if (!input) {
        return;
      }
      function updateLabel() {
        if (label && input.files && input.files.length) {
          var f = input.files[0];
          label.textContent = f.name + " (" + Math.max(1, Math.round(f.size / 1024)) + " KB)";
          zone.classList.add("has-file");
        }
      }
      input.addEventListener("change", updateLabel);
      ["dragenter", "dragover"].forEach(function (evtName) {
        zone.addEventListener(evtName, function (ev) {
          ev.preventDefault();
          zone.classList.add("is-dragover");
        });
      });
      ["dragleave", "drop"].forEach(function (evtName) {
        zone.addEventListener(evtName, function (ev) {
          ev.preventDefault();
          zone.classList.remove("is-dragover");
        });
      });
      zone.addEventListener("drop", function (ev) {
        if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
          input.files = ev.dataTransfer.files;
          updateLabel();
        }
      });
    })(dropzones[d]);
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.method.toLowerCase() !== "post") {
      return;
    }
    var btn = form.querySelector("button[data-loading-label]");
    if (btn && !btn.disabled) {
      btn.setAttribute("aria-busy", "true");
      btn.classList.add("is-loading");
      btn.textContent = btn.getAttribute("data-loading-label");
    }
  });

  var fieldsContainer = document.querySelector(".template-fields");
  if (!fieldsContainer) {
    return;
  }

  var countBadge = document.querySelector(".field-count");
  var maxFields = countBadge ? (countBadge.textContent.split("/")[1] || "50").trim() : "50";

  function syncVisibleFields() {
    var allCards = fieldsContainer.querySelectorAll("fieldset.template-field");
    var visibleIndex = 0;
    for (var j = 0; j < allCards.length; j++) {
      var card = allCards[j];
      var del = card.querySelector(".remove-field input[type='checkbox']");
      var isDeleted = Boolean(del && del.checked);
      card.hidden = isDeleted;
      if (isDeleted) {
        var controls = card.querySelectorAll("input, select, textarea");
        for (var k = 0; k < controls.length; k++) {
          if (controls[k] !== del) {
            controls[k].removeAttribute("required");
          }
        }
      } else {
        visibleIndex += 1;
        var numEl = card.querySelector(".field-number");
        if (numEl) {
          var prefix = numEl.getAttribute("data-label") || numEl.textContent.replace(/\s+\d+$/, "").trim();
          numEl.textContent = prefix + " " + visibleIndex;
        }
      }
    }
    if (countBadge) {
      countBadge.textContent = visibleIndex + " / " + maxFields;
    }
  }

  fieldsContainer.addEventListener("change", function (event) {
    if (event.target && event.target.matches(".remove-field input[type='checkbox']")) {
      syncVisibleFields();
    }
  });

  syncVisibleFields();
});
