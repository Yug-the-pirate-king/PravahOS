/* ---- Toastr global config ---- */
toastr.options = {
  closeButton: true,
  progressBar: true,
  positionClass: "toast-top-right",
  timeOut: 4000,
  extendedTimeOut: 1500,
  showEasing: "swing",
  hideEasing: "linear",
  showMethod: "fadeIn",
  hideMethod: "fadeOut",
  preventDuplicates: true,
};

/* ---- Pace.js config ---- */
window.paceOptions = {
  ajax: true,
  document: true,
  eventLag: false,
  elements: false,
};

/* ---- Theme Switcher (Light / Dark / System) ---- */
function applyPravahTheme(theme) {
  var isDark =
    theme === "dark" ||
    (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", isDark);
  var meta = document.querySelector("meta[name='theme-color']");
  if (meta) {
    meta.setAttribute("content", isDark ? "#020817" : "#ffffff");
  }
  $(".theme-choice").each(function() {
    $(this).toggleClass("is-selected", $(this).data("theme-value") === theme);
  });
  $(document).trigger("pravah:theme-changed", { theme: theme, isDark: isDark });
}

function setPravahTheme(theme) {
  localStorage.setItem("pravah-theme", theme);
  applyPravahTheme(theme);
}

/* ---- Alert / confirm helpers (SweetAlert2 + Toastr) ---- */
function alert_dialog(text) {
  Swal.fire({
    icon: "error",
    title: "Error",
    text: text,
    confirmButtonText: "OK",
    customClass: { popup: "swal-pravah" },
  });
}

function confirm_dialog(title, text, callbacks) {
  Swal.fire({
    title: title,
    text: text,
    icon: "question",
    showCancelButton: true,
    confirmButtonText: "Confirm",
    cancelButtonText: "Cancel",
    customClass: { popup: "swal-pravah" },
  }).then(function(result) {
    if (result.isConfirmed && callbacks && callbacks.ok) {
      callbacks.ok();
    } else if (!result.isConfirmed && callbacks && callbacks.cancel) {
      callbacks.cancel();
    }
  });
}

function mdtoast_success(text) {
  toastr.success(text);
}

function mdtoast_error(text) {
  toastr.error(text);
}

function toast_info(text) {
  toastr.info(text);
}

function toast_warning(text) {
  toastr.warning(text);
}

function find_datatable_rows_all(datatable_obj) {
  return datatable_obj.rows().nodes().filter(function(row) {
    return $(row).find("input:checkbox");
  }).map($);
}

function find_datatable_rows_clicked(datatable_obj) {
  return datatable_obj.rows().nodes().filter(function(row) {
    return $(row).find("input:checkbox").is(":checked");
  }).map($);
}

$.extend({
  StandardPost: function(url, args){
    let form = $("<form method='post' hidden></form>");
    let input;
    $(document.body).append(form);
    form.attr({"action": url});
    $.each(args, function(key, value) {
      if ($.isArray(value)) {
        input = $("<select type='hidden' multiple></select>");
        input.attr({"name": key});
        value.forEach(function(value_) {
          input.append("<option value=" + value_ + "></option>")
        });
      } else {
        input = $("<input type='hidden'>");
        input.attr({"name": key});
      }
      input.val(value);
      form.append(input);
    });
    form.append(
      $("<input type='hidden' name='csrfmiddlewaretoken' value='" + $("[name='csrfmiddlewaretoken']").val() + "'>")
    );
    form.submit();
    form.remove();
  }
});

$(document).ready(function() {
  /* Sync theme switcher UI */
  applyPravahTheme(localStorage.getItem("pravah-theme") || "light");

  $(".theme-choice").on("click", function() {
    setPravahTheme($(this).data("theme-value"));
  });

  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function() {
      if ((localStorage.getItem("pravah-theme") || "light") === "system") {
        applyPravahTheme("system");
      }
    });
  }

  /* Sign-out confirmation (shadcn-admin SignOutDialog pattern) */
  $(".js-signout-link").on("click", function(e) {
    e.preventDefault();
    var href = $(this).attr("href");
    confirm_dialog(
      "Sign out",
      "Are you sure you want to sign out? You will need to sign in again to access your workspace.",
      {
        ok: function() {
          window.location.href = href;
        }
      }
    );
  });

  /* Command Menu (⌘K / Ctrl+K) */
  var $cmdModal = $("#pravah-command-dialog");
  var $cmdInput = $("#cmd-search-input");
  var $cmdItems = $("#cmd-results-list .cmd-nav-item");
  var $cmdWaybillBtn = $("#cmd-waybill-trigger");
  var $cmdWaybillLabel = $("#cmd-waybill-query-label");
  var $cmdEmpty = $("#cmd-empty-state");

  function openCommandMenu() {
    $cmdInput.val("");
    filterCommandItems("");
    $cmdModal.modal("show");
  }

  function submitWaybillQuickSearch(query) {
    var q = (query || "").trim();
    if (!q) return;
    $("#cmd-waybill-search-input").val(q);
    $("#cmd-waybill-search-form").submit();
  }

  function filterCommandItems(query) {
    var raw = (query || "").trim();
    var q = raw.toLowerCase();
    var visibleCount = 0;

    if (raw.length > 0) {
      $cmdWaybillLabel.text(raw);
      $cmdWaybillBtn.removeClass("d-none");
    } else {
      $cmdWaybillBtn.addClass("d-none");
    }

    $cmdItems.each(function() {
      var text = ($(this).data("cmd-text") || $(this).text()).toLowerCase();
      var match = !q || text.indexOf(q) !== -1;
      $(this).toggleClass("d-none", !match).removeClass("is-focused");
      if (match) visibleCount++;
    });

    $cmdWaybillBtn.removeClass("is-focused");
    $cmdEmpty.toggleClass("d-none", visibleCount > 0 || raw.length > 0);
    $("#cmd-results-list .cmd-item").not(".d-none").first().addClass("is-focused");
  }

  $("#cmd-menu-trigger").on("click", openCommandMenu);

  $cmdWaybillBtn.on("click", function() {
    submitWaybillQuickSearch($cmdInput.val());
  });

  $cmdModal.on("shown.bs.modal", function() {
    $cmdInput.trigger("focus");
  });

  $cmdInput.on("input", function() {
    filterCommandItems($(this).val());
  });

  $cmdInput.on("keydown", function(e) {
    var $visible = $("#cmd-results-list .cmd-item").not(".d-none");
    if (e.key === "ArrowDown" && $visible.length) {
      e.preventDefault();
      var idx = $visible.index($visible.filter(".is-focused"));
      var next = (idx + 1) % $visible.length;
      $visible.removeClass("is-focused").eq(next).addClass("is-focused");
    } else if (e.key === "ArrowUp" && $visible.length) {
      e.preventDefault();
      var idxUp = $visible.index($visible.filter(".is-focused"));
      var prev = (idxUp - 1 + $visible.length) % $visible.length;
      $visible.removeClass("is-focused").eq(prev).addClass("is-focused");
    } else if (e.key === "Enter") {
      e.preventDefault();
      var $target = $visible.filter(".is-focused").first();
      if ($target.length) {
        $target[0].click();
      } else if ($cmdInput.val().trim()) {
        submitWaybillQuickSearch($cmdInput.val());
      }
    }
  });

  $(document).on("click", "[data-cmd-theme]", function() {
    setPravahTheme($(this).data("cmd-theme"));
    $cmdModal.modal("hide");
  });

  $(document).on("keydown", function(e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if ($cmdModal.hasClass("show")) {
        $cmdModal.modal("hide");
      } else {
        openCommandMenu();
      }
    }
  });

  /* Existing form & table plugins */
  duDatepicker(".md-date-picker", {format: 'yyyy-mm-dd', auto: true, i18n: 'en', maxDate: 'today'});
  mdtimepicker(".md-time-picker", {is24hour: true});
  $(".md-date-picker, .md-time-picker").removeAttr("readonly");
  $(".select2").select2({
    theme: "bootstrap4",
    dropdownCssClass: "text-sm",
    width: "style",
    minimumResultsForSearch: 5,
  });
  $(".multiple-select").multipleSelect({
    placeholder: "Unspecified",
    formatSelectAll: function() {return "[Select All]"},
    formatAllSelected: function() {return "All"},
    formatCountSelected: function(count, total) {return count + " selected"},
    formatNoMatchesFound: function() {return "None selected"},
  });
  $('[data-widget="pushmenu"]').click(function() {
    Cookies.set("ui_enable_sidebar_collapse", Cookies.get("ui_enable_sidebar_collapse") !== "true");
  });
  // Globally disable Enter-to-submit on focused inputs unless data-allow_enter_submit is set
  $(".content-wrapper form input").keypress(function(e) {
    if (e.keyCode === 13 && $(this).attr("data-allow_enter_submit") === undefined) {
      e.preventDefault();
    }
  });
});
