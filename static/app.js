document.addEventListener("DOMContentLoaded", function () {
  var selectors = document.querySelectorAll("select[data-autosubmit]");
  for (var i = 0; i < selectors.length; i++) {
    selectors[i].addEventListener("change", function (event) {
      if (event.target.form) {
        event.target.form.submit();
      }
    });
  }
});
