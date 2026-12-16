/* stroke_colours.js -- the colour of a stroke's beat mark and bar on the Strokes page
 * (and the ring page, which draws the same list): the colour of the BELL that rang,
 * not of the channel.  The colours come from the one identity table, BELL_IDENTITY in
 * bells/static/js/bell_band.js: the page carries each bell's screen colour, worked out
 * from it by bell_colour.py, as JSON (id "bell-colours", see events_live.py).
 * A stroke with no known bell (its channel was not mapped when it rang) gets no colour
 * (null): the list draws it as a hollow dashed outline, so it is never taken for bell 8,
 * whose grey is a solid mark.
 * Included inline by live_panel.html; exported for the node tests. */
(function () {
  "use strict";
  var UNKNOWN = "unknown";          // class added to the mark and bar of a stroke with no bell

  function colourFor(bell, colours) {
    if (bell === null || bell === undefined || !colours) return null;
    var c = colours[String(bell)];
    return typeof c === "string" && c ? c : null;
  }

  /* paint the mark and the bar from the centre line to it */
  function paint(mark, bar, bell, colours) {
    var c = colourFor(bell, colours);
    if (c === null) {
      mark.className += " " + UNKNOWN;
      bar.className += " " + UNKNOWN;
      return null;
    }
    mark.style.background = c;
    bar.style.background = c;       // the bar keeps its CSS opacity, so it stays pale
    return c;
  }

  var api = { colourFor: colourFor, paint: paint, UNKNOWN: UNKNOWN };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  window.StrokeColours = api;
})();
