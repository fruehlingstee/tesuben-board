// テス勉ヘルプ板 — 小さな補助機能（JavaScriptがなくても掲示板は使えます）
(function () {
  "use strict";

  // ---- テストまでのカウントダウン（日付はこの端末の localStorage にだけ保存）
  var KEY = "tesuben-test-date";
  var box = document.querySelector("[data-countdown]");
  if (box) {
    var chip = box.querySelector("[data-countdown-toggle]");
    var form = box.querySelector("[data-countdown-form]");
    var input = form.querySelector("input[type=date]");
    var clear = box.querySelector("[data-countdown-clear]");

    var load = function () {
      try { return localStorage.getItem(KEY) || ""; } catch (e) { return ""; }
    };
    var save = function (v) {
      try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY); } catch (e) { /* 保存できない環境 */ }
    };
    var render = function () {
      var v = load();
      input.value = v;
      chip.textContent = "";
      if (!v) { chip.textContent = "テスト日を設定"; return; }
      var today = new Date(); today.setHours(0, 0, 0, 0);
      var parts = v.split("-");
      var day = new Date(+parts[0], +parts[1] - 1, +parts[2]);
      var diff = Math.round((day - today) / 86400000);
      if (diff > 0) {
        chip.append("テストまで あと ");
        var s = document.createElement("strong"); s.textContent = String(diff);
        chip.append(s, " 日");
      } else if (diff === 0) {
        chip.textContent = "今日からテスト！がんばれ";
      } else {
        chip.textContent = "テストおつかれさま（日付を変更）";
      }
    };
    var toggle = function (open) {
      form.hidden = !open;
      chip.setAttribute("aria-expanded", String(open));
      if (open) input.focus();
    };

    chip.addEventListener("click", function () { toggle(form.hidden); });
    form.addEventListener("submit", function (e) {
      e.preventDefault(); save(input.value); render(); toggle(false); chip.focus();
    });
    clear.addEventListener("click", function () { save(""); render(); toggle(false); chip.focus(); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !form.hidden) { toggle(false); chip.focus(); }
    });
    box.hidden = false;
    render();
  }

  // ---- 写真のプレビューとサイズチェック
  var fileInput = document.querySelector("[data-image-input]");
  var preview = document.querySelector("[data-image-preview]");
  if (fileInput && preview) {
    fileInput.addEventListener("change", function () {
      var f = fileInput.files && fileInput.files[0];
      fileInput.setCustomValidity("");
      if (!f) { preview.hidden = true; return; }
      if (f.size > 5 * 1024 * 1024) {
        fileInput.setCustomValidity("画像は5MB以内にしてください。");
        fileInput.reportValidity();
        preview.hidden = true;
        return;
      }
      preview.src = URL.createObjectURL(f);
      preview.hidden = false;
    });
  }

  // ---- エラーがあるときは、エラー表示に移動する
  var err = document.querySelector("[data-focus-on-load]");
  if (err) err.focus();
})();
