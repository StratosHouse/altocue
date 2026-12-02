/* Stage kit engine (Altocue example). Every frame is a pure function of time: HyperFrames announces each frame
   with "hf-seek" and draw(t) sets every style from t alone. No CSS animation or transition anywhere.

   Scenes     <div class="sc [full]" id="x" data-in="1.2" data-out="4.5" [data-fi="0.25"] [data-fo="0.2"]>
              "full" scenes are opaque and cover the presenter card. Altocue's stage lint caps them at 10 s.
   Landings   any element with data-at="2.1" [data-fx="rise|fade|pop|drop|wipe|grow|draw|slide"] [data-dur="0.5"]
              [data-off="5.0"] (fades out again over 0.25 s) [data-float="1"] (a slow drift once landed, for depth)
   Counters   data-count="0,76" with data-at and data-dur; [data-dec="1"] decimals while counting
   Rings      <circle data-ring="0.51" pathLength="100" data-at data-dur>  draws the stroke to that share
   Push       class "push" inside a scene: a slow 1 to 1.04 scale across the scene, so a calm frame still lives
   Scene code ST.on("x", function (t, local, el) { ... })  runs each frame the scene is on screen */
(function () {
  var root = document.getElementById("st-root");
  var qa = function (s, el) { return Array.prototype.slice.call((el || root).querySelectorAll(s)); };
  var C = function (x) { return x < 0 ? 0 : x > 1 ? 1 : x; };
  var E = {
    out: function (x) { x = C(x); return 1 - Math.pow(1 - x, 3); },
    io: function (x) { x = C(x); return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; },
    back: function (x) { x = C(x); var c = 1.4; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); }
  };
  var EPS = 2e-3;  // the renderer hands a page its time cut to the millisecond
  var ST = window.ST = { C: C, E: E, fns: {}, cuts: [], total: 0, end: 0, on: function (id, fn) { ST.fns[id] = fn; } };

  function land(el) {
    var d = el.dataset, o = { el: el, at: parseFloat(d.at), fx: d.fx || "rise", dur: parseFloat(d.dur || 0.5),
      off: d.off ? parseFloat(d.off) : null, float: d.float === "1", base: el.getAttribute("transform") || "" };
    if (d.count) { var c = d.count.split(","); o.c0 = parseFloat(c[0]); o.c1 = parseFloat(c[1]); o.dec = parseInt(d.dec || 0, 10); }
    if (d.ring) o.ring = parseFloat(d.ring);
    if (o.fx === "draw" && el.getTotalLength) o.len = el.getTotalLength();
    return o;
  }
  var scenes = qa(".sc").map(function (el) {
    return { el: el, id: el.id, a: parseFloat(el.dataset.in), b: parseFloat(el.dataset.out), fi: parseFloat(el.dataset.fi || 0),
      fo: parseFloat(el.dataset.fo || 0), lands: qa("[data-at]", el).map(land), push: qa(".push", el) };
  });
  var always = qa("[data-at]").filter(function (el) { return !el.closest(".sc"); }).map(land);

  function drawLand(o, t) {
    var p = (t - o.at) / o.dur, s = o.el.style, vis = p > 0 ? 1 : 0, e = E.out(p), drift = "";
    if (o.off != null) vis *= 1 - C((t - o.off) / 0.25);
    if (o.float && p >= 1) drift = " translate(0px," + (Math.sin((t - o.at) * 1.3) * 4).toFixed(2) + "px)";
    if (o.fx === "rise") { s.opacity = (e * vis).toFixed(4); s.transform = "translateY(" + ((1 - e) * 40).toFixed(2) + "px)" + drift; }
    else if (o.fx === "fade") { s.opacity = (C(p) * vis).toFixed(4); if (drift) s.transform = drift; }
    else if (o.fx === "pop") { var b = E.back(p); s.opacity = (C(p * 2.5) * vis).toFixed(4); s.transform = "scale(" + (0.6 + 0.4 * b).toFixed(4) + ")" + drift; }
    else if (o.fx === "drop") { var d = E.back(p); s.opacity = (C(p * 3) * vis).toFixed(4); s.transform = "translateY(" + ((1 - d) * -120).toFixed(2) + "px)" + drift; }
    else if (o.fx === "slide") { s.opacity = (C(p * 2) * vis).toFixed(4); s.transform = "translateX(" + ((1 - e) * -90).toFixed(2) + "px)" + drift; }
    else if (o.fx === "wipe") { s.opacity = vis ? "1" : "0"; s.clipPath = "inset(-20px " + ((1 - E.io(p)) * 100).toFixed(2) + "% -20px -20px)"; }
    else if (o.fx === "grow") { s.opacity = vis ? "1" : "0"; s.transform = "scaleX(" + E.io(p).toFixed(4) + ")"; }
    else if (o.fx === "draw") { s.opacity = vis ? "1" : "0"; s.strokeDasharray = o.len; s.strokeDashoffset = ((1 - E.io(p)) * o.len).toFixed(2); }
    if (o.c1 != null) {
      var v = o.c0 + (o.c1 - o.c0) * E.out(p);
      o.el.textContent = p >= 1 ? o.c1.toFixed(0) : v.toFixed(o.dec);
      if (o.fx !== "fade" && o.fx !== "rise" && o.fx !== "pop") s.opacity = vis ? "1" : "0";
    }
    if (o.ring != null) { s.strokeDasharray = "100 100"; s.strokeDashoffset = (100 - 100 * o.ring * E.io(p)).toFixed(3); s.opacity = vis ? "1" : "0"; }
  }

  function draw(t) {
    t = Math.max(0, t || 0);
    for (var i = 0; i < always.length; i++) drawLand(always[i], t);
    for (i = 0; i < scenes.length; i++) {
      var s = scenes[i], on = t >= s.a - EPS && t < s.b - EPS;
      s.el.style.display = on ? "block" : "none";
      if (!on) continue;
      var o = 1; if (s.fi) o *= C((t - s.a) / s.fi + 0.2); if (s.fo) o *= C((s.b - t) / s.fo);
      s.el.style.opacity = o.toFixed(4);
      var k = C((t - s.a) / Math.max(s.b - s.a, 0.1));
      for (var j = 0; j < s.push.length; j++) s.push[j].style.transform = "scale(" + (1 + 0.04 * k).toFixed(5) + ")";
      for (j = 0; j < s.lands.length; j++) drawLand(s.lands[j], t);
      if (ST.fns[s.id]) ST.fns[s.id](t, t - s.a, s.el);
    }
    if (ST.fns["*"]) ST.fns["*"](t, t, root);
  }
  window.addEventListener("hf-seek", function (event) { draw(event.detail.time); });
  ST.draw = draw;
  ST.ready = function () { draw(window.__hfThreeTime || 0); };
})();
