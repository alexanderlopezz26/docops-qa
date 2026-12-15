document.addEventListener("DOMContentLoaded", function () {
  var selectors = document.querySelectorAll("select[data-autosubmit]");
  for (var i = 0; i < selectors.length; i++) {
    selectors[i].addEventListener("change", function (event) {
      if (event.target.form) {
        event.target.form.submit();
      }
    });
  }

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
