/* mariabarrera.info — mejoras progresivas.
   Sin JavaScript el sitio funciona igual: el menú queda oculto en móvil,
   los filtros muestran todas las propiedades y las miniaturas abren la foto. */
(function () {
  "use strict";

  /* ---- menú móvil ---- */
  var toggle = document.querySelector(".nav-toggle");
  var mobileNav = document.getElementById("mobile-nav");
  if (toggle && mobileNav) {
    toggle.addEventListener("click", function () {
      var open = mobileNav.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    mobileNav.addEventListener("click", function (e) {
      if (e.target.closest("a")) {
        mobileNav.classList.remove("is-open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  /* ---- filtros del catálogo ---- */
  var cards = Array.prototype.slice.call(document.querySelectorAll("#catalog-cards .card"));
  var opSel = document.getElementById("f-op");
  var zoneSel = document.getElementById("f-zone");
  var bedsSel = document.getElementById("f-beds");
  var countEl = document.getElementById("catalog-count");
  var emptyEl = document.getElementById("catalog-empty");

  function applyFilters() {
    if (!cards.length) return;
    var op = opSel ? opSel.value : "all";
    var zone = zoneSel ? zoneSel.value : "all";
    var beds = bedsSel ? parseInt(bedsSel.value, 10) || 0 : 0;
    var shown = 0;
    cards.forEach(function (card) {
      var ok = true;
      if (op !== "all" && card.dataset.op !== op) ok = false;
      if (zone !== "all" && card.dataset.zone !== zone) ok = false;
      if (beds > 0 && (parseInt(card.dataset.beds, 10) || 0) < beds) ok = false;
      card.hidden = !ok;
      if (ok) shown++;
    });
    if (countEl) {
      var one = countEl.dataset.one || "propiedad";
      var many = countEl.dataset.many || "propiedades";
      countEl.textContent = shown + " " + (shown === 1 ? one : many);
    }
    if (emptyEl) emptyEl.hidden = shown !== 0;
  }

  [opSel, zoneSel, bedsSel].forEach(function (sel) {
    if (sel) sel.addEventListener("change", applyFilters);
  });

  /* Enlace de las tarjetas de zona: precarga el filtro y baja al catálogo. */
  document.querySelectorAll("[data-zone-link]").forEach(function (link) {
    link.addEventListener("click", function () {
      if (zoneSel) {
        zoneSel.value = link.dataset.zoneLink;
        applyFilters();
      }
    });
  });

  /* ---- galería de la ficha ---- */
  var mainImg = document.getElementById("gallery-main");
  var counter = document.getElementById("gallery-count");
  var thumbs = document.querySelectorAll("#gallery-thumbs [data-src]");
  if (mainImg && thumbs.length) {
    thumbs.forEach(function (thumb) {
      thumb.addEventListener("click", function (e) {
        e.preventDefault();
        var full = thumb.dataset.src.replace(/\.jpg$/, "-1600.jpg");
        mainImg.src = full;
        var big = thumb.getAttribute("href");
        if (big) mainImg.src = big;
        thumbs.forEach(function (t) {
          t.classList.remove("is-active");
        });
        thumb.classList.add("is-active");
        if (counter) counter.textContent = parseInt(thumb.dataset.index, 10) + 1 + " / " + thumbs.length;
        mainImg.scrollIntoView({ block: "nearest", behavior: "smooth" });
      });
    });
  }
})();
