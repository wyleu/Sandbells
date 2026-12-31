
/* channel 1 light through the day: show / hide the panel (sandheads page) */
(function () {
  var panel = document.getElementById("pt-day");
  var open = document.getElementById("pt-day-open");
  var close = document.getElementById("pt-day-close");
  var header = document.getElementById("align-header");
  if (!panel || !open || !close) return;
  function show(on) {
    if (on && header) panel.style.setProperty("--pt-day-top", header.offsetHeight + "px");
    panel.hidden = !on;
    open.setAttribute("aria-expanded", on ? "true" : "false");
  }
  open.addEventListener("click", function () { show(panel.hidden); });
  close.addEventListener("click", function () { show(false); });
  var tabs = document.getElementById("align-heads");
  if (tabs) tabs.addEventListener("click", function () { show(false); });
  if (window.location.search.indexOf("light=1") >= 0) show(true);
})();
