// Welcome page: theme shared with the app ("ve.theme"), the sign-in dialog, and the particle map of Vietnam.
// Its only request is the sign-in POST to /auth/login; the map points come from vn-points.js, served next to this file.
(function () {
  var root = document.documentElement;
  try {
    var t = localStorage.getItem("ve.theme");
    if (t === "light" || t === "dark") root.dataset.theme = t;
    var q = /[?&]theme=(light|dark)/.exec(location.search);   // same override as the app's index.html
    if (q) root.dataset.theme = q[1];
    var m = localStorage.getItem("ve.motion") || "system";     // the app's setting; without one, the OS preference
    root.dataset.motion = m === "reduced" || (m === "system" && matchMedia("(prefers-reduced-motion: reduce)").matches) ? "reduced" : "full";
  } catch (e) {}

  document.addEventListener("DOMContentLoaded", function () {
    var scene = Scene(document.getElementById("sky"));
    var theme = document.getElementById("theme");
    if (theme) theme.addEventListener("click", function () {
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
      try { localStorage.setItem("ve.theme", root.dataset.theme); } catch (e) {}
      scene.recolor();
    });
    SignIn();
  });

  // Sign-in dialog: posts { username, password, next } as JSON to /auth/login (same origin; the session cookie is HttpOnly,
  // nothing is kept in the page or in storage). Errors are shown in plain words, never the server's details.
  function SignIn() {
    var modal = document.getElementById("signin"), form = document.getElementById("signin-form");
    if (!modal || !form) return;
    var user = document.getElementById("u"), pass = document.getElementById("p"), err = document.getElementById("signin-error");
    var submit = document.getElementById("signin-submit"), reveal = document.getElementById("reveal");
    var next = new URLSearchParams(location.search).get("next") || "/", opener = null;

    function open(target, from) {
      if (target) next = target;
      opener = from || null;
      err.textContent = "";
      modal.hidden = false;
      document.body.classList.add("modal-open");
      (user.value ? pass : user).focus();
    }
    function close() {
      modal.hidden = true;
      document.body.classList.remove("modal-open");
      pass.value = "";
      if (opener) opener.focus();
    }
    document.querySelectorAll("[data-next]").forEach(function (el) {
      el.addEventListener("click", function (e) { e.preventDefault(); open(el.getAttribute("data-next"), el); });
    });
    modal.querySelectorAll("[data-close]").forEach(function (el) { el.addEventListener("click", close); });
    modal.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !submit.disabled) close();
      if (e.key === "Tab") {                                 // keep keyboard focus inside the dialog
        var f = modal.querySelectorAll("button, input"), first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    reveal.addEventListener("click", function () {
      var show = pass.type === "password";
      pass.type = show ? "text" : "password";
      reveal.textContent = show ? "Ẩn" : "Hiện";
      reveal.setAttribute("aria-pressed", String(show));
    });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      if (!user.value.trim() || !pass.value) { err.textContent = "Nhập tên đăng nhập và mật khẩu."; return; }
      submit.disabled = true;
      submit.textContent = "Đang đăng nhập…";
      err.textContent = "";
      fetch("/auth/login", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
                             body: JSON.stringify({ username: user.value.trim(), password: pass.value, next: next }) })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (b) { return { status: r.status, body: b }; }); })
        .then(function (r) {
          if (r.status === 200 && r.body.ok) { pass.value = ""; location.assign(r.body.next || "/"); return; }
          err.textContent = r.status === 401 ? "Tên đăng nhập hoặc mật khẩu chưa đúng."
            : r.status === 429 ? "Đăng nhập tạm khóa vì nhập sai nhiều lần. Thử lại sau khoảng 15 phút."
            : "Chưa đăng nhập được. Thử lại sau ít phút.";
          pass.select();
        })
        .catch(function () { err.textContent = "Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại."; })
        .then(function () { submit.disabled = false; if (submit.textContent !== "Sign in") submit.textContent = "Sign in"; });
    });
    if (location.hash === "#signin" || new URLSearchParams(location.search).has("next")) open();
  }

  function Scene(canvas) {
    var noop = { recolor: function () {} };
    if (!canvas || !canvas.getContext || !window.VN_POINTS) return noop;
    var ctx = canvas.getContext("2d");
    var still = root.dataset.motion === "reduced";
    var W = 0, H = 0, dpr = 1, small = false;
    var mouse = { x: 0, y: 0, tx: 0, ty: 0 };
    var sprites = {};
    var dark = true;

    function sprite(color) {                                   // soft round glow, drawn once per colour
      var s = document.createElement("canvas"); s.width = s.height = 32;
      var g = s.getContext("2d"), r = g.createRadialGradient(16, 16, 0, 16, 16, 16);
      r.addColorStop(0, color); r.addColorStop(0.25, color); r.addColorStop(1, "rgba(0,0,0,0)");
      g.fillStyle = r; g.fillRect(0, 0, 32, 32);
      return s;
    }
    function recolor() {
      dark = root.dataset.theme !== "light";
      sprites = dark
        ? { map: sprite("rgba(255,190,60,1)"), edge: sprite("rgba(255,246,226,1)"), dust: sprite("rgba(70,160,255,1)") }     // gold land, soft white borders, blue stars
        : { map: sprite("rgba(184,122,0,1)"), edge: sprite("rgba(120,82,0,1)"), dust: sprite("rgba(0,103,208,1)") };
      if (still) draw(9);
    }

    // ---- Vietnam: particles fly in from a random scatter to their place on the map
    var V = window.VN_POINTS, map = [];
    for (var i = 0; i < V.p.length; i += 3) map.push({ x: V.p[i], y: V.p[i + 1], edge: V.p[i + 2], sx: Math.random(), sy: Math.random(), ph: Math.random() * 6.28, d: Math.random() * 0.6 });
    var mapBox = { x: 0, y: 0, s: 1 };

    var dust = [];
    for (var d = 0; d < 700; d++) dust.push({ x: Math.random(), y: Math.random(), z: 0.2 + Math.random() * 0.8, ph: Math.random() * 6.28, f: 0.6 + Math.random() * 2.2 });   // small blue stars

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      W = canvas.clientWidth; H = canvas.clientHeight; small = W < 760;
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var s = Math.min(H / V.h, W * 0.98 / V.w);                    // full window height (larger would cut off Trường Sa)
      mapBox = { s: s, x: W / 2 - V.w * s * 0.3, y: (H - V.h * s) / 2 + 2 };   // centre on the mainland (the archipelagos lie east)
      if (still) draw(9);
    }

    function dot(img, x, y, size, alpha) { if (alpha <= 0.01) return; ctx.globalAlpha = alpha > 1 ? 1 : alpha; ctx.drawImage(img, x - size / 2, y - size / 2, size, size); }

    function draw(t) {
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 1;
      ctx.clearRect(0, 0, W, H);
      ctx.globalCompositeOperation = dark ? "lighter" : "source-over";
      mouse.x += (mouse.tx - mouse.x) * 0.05; mouse.y += (mouse.ty - mouse.y) * 0.05;
      var px = mouse.x * 14, py = mouse.y * 10;
      var intro = Math.min(1, t / 2.2), ease = 1 - Math.pow(1 - intro, 3);
      var fade = small ? 0.55 : 1;
      var i;

      for (i = 0; i < dust.length; i++) {
        var o = dust[i], dx = (o.x * W + t * 3 * o.z) % W, dy = o.y * H + Math.sin(t * 0.3 + o.ph) * 4;
        var tws = 0.5 + 0.5 * Math.sin(t * o.f + o.ph);                     // twinkle
        dot(sprites.dust, dx + px * o.z * 0.5, dy + py * o.z * 0.5, 1.6 + o.z * 3.4 * (0.7 + 0.3 * tws), (0.25 + 0.6 * o.z) * (0.35 + 0.65 * tws) * (small ? 0.8 : 1));
      }
      var step = small ? 2 : 1;
      for (i = 0; i < map.length; i += step) {
        var p = map[i], e = Math.min(1, Math.max(0, (ease - p.d * 0.5) / (1 - p.d * 0.5)));
        var tx = mapBox.x + p.x * mapBox.s + px, ty = mapBox.y + p.y * mapBox.s + py;
        var x = p.sx * W + (tx - p.sx * W) * e, y = p.sy * H + (ty - p.sy * H) * e;
        var tw = 0.55 + 0.45 * Math.sin(t * 1.6 + p.ph);
        dot(p.edge ? sprites.edge : sprites.map, x, y, p.edge ? 4.8 : 4.6, (p.edge ? 0.6 : 0.62) * tw * fade * (dark ? 1 : 0.9));
      }
      // a slow band of light running down the country
      var scan = (t * 0.12) % 1.4 - 0.2;
      if (ease > 0.95) for (i = 0; i < map.length; i += 3) {
        var pp = map[i], dd = Math.abs(pp.y / V.h - scan);
        if (dd < 0.04) dot(sprites.edge, mapBox.x + pp.x * mapBox.s + px, mapBox.y + pp.y * mapBox.s + py, 9, (0.04 - dd) * 9 * fade);
      }

    }

    var t0 = performance.now();
    function loop(now) { draw((now - t0) / 1000); requestAnimationFrame(loop); }
    window.addEventListener("resize", resize);
    window.addEventListener("pointermove", function (e) { mouse.tx = e.clientX / (W || 1) - 0.5; mouse.ty = e.clientY / (H || 1) - 0.5; });
    recolor(); resize();
    if (still) draw(9); else requestAnimationFrame(loop);
    return { recolor: recolor };
  }
})();
