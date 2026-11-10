// 올리면 바로 뜨는 카드(.ui-tip). [data-tipbox] 안의 [data-tip]에 마우스나 키보드 포커스를 올리면 뜬다.
// data-tip = 첫 줄(굵게), data-hint = 아래 줄들("|"로 구분). data-i가 같은 범례 줄에 올려도 같은 조각이 뜬다.
(function () {
  function source(el) {
    if (el.dataset.tip !== undefined) return el;
    var box = el.closest("[data-tipbox]");
    return box && box.querySelector('[data-tip][data-i="' + el.dataset.i + '"]');
  }
  function hide(box) {
    var tip = box.querySelector(".ui-tip");
    if (tip) tip.hidden = true;
    box.querySelectorAll("[data-tip].on,[data-tip].dim").forEach(function (s) { s.classList.remove("on", "dim"); });
  }
  function show(box, src, x, y) {
    var tip = box.querySelector(".ui-tip");
    if (!tip) return;
    box.querySelectorAll("[data-tip][data-i]").forEach(function (s) {
      s.classList.toggle("on", s === src); s.classList.toggle("dim", s !== src);
    });
    tip.replaceChildren();
    var b = document.createElement("b"); b.textContent = src.dataset.tip; tip.append(b);
    (src.dataset.hint ? src.dataset.hint.split("|") : []).forEach(function (t) {
      var d = document.createElement("div"); d.textContent = t; tip.append(d);
    });
    tip.hidden = false;
    var r = box.getBoundingClientRect();
    tip.style.left = Math.max(0, Math.min(x - r.left + 14, r.width - tip.offsetWidth)) + "px";
    tip.style.top = (y - r.top + 16) + "px";
  }
  var cur = null;
  document.addEventListener("mousemove", function (e) {
    var el = e.target.closest && e.target.closest("[data-tip],[data-i]");
    var box = el && el.closest("[data-tipbox]"), src = el && source(el);
    if (cur && cur !== box) hide(cur);
    cur = box && src ? box : null;
    if (cur) show(cur, src, e.clientX, e.clientY);
  });
  document.addEventListener("focusin", function (e) {
    var box = e.target.closest && e.target.closest("[data-tipbox]"), src = box && source(e.target);
    if (!src || src.dataset.tip === undefined) return;
    var r = src.getBoundingClientRect();
    show(box, src, r.left + r.width / 2, r.top + r.height / 2);
  });
  document.addEventListener("focusout", function (e) {
    var box = e.target.closest && e.target.closest("[data-tipbox]");
    if (box) hide(box);
  });
})();
