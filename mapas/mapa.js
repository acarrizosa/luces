/* Interactive district maps for analisis.qmd.
   Draws every .mapa-distritos element from the JSON inside it (written by
   mapas/cartograma.py). Safe to load more than once on a page. */
(function () {
  "use strict";
  if (window.MapaDistritos) { window.MapaDistritos.iniciarTodos(); return; }

  var SVG_NS = "http://www.w3.org/2000/svg";
  var ZOOM_MAX = 16;

  // Elements are built with textContent / setAttribute only: names come from data files.
  function crear(tag, attrs, padre, texto, ns) {
    var e = ns ? document.createElementNS(ns, tag) : document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (texto != null) e.textContent = texto;
    if (padre) padre.appendChild(e);
    return e;
  }
  function svg(tag, attrs, padre) { return crear(tag, attrs, padre, null, SVG_NS); }

  // Arcs arrive as integers: the first point absolute, then differences.
  function decodificar(geo) {
    return geo.arcos.map(function (a) {
      var pts = [], x = 0, y = 0;
      for (var i = 0; i < a.length; i += 2) {
        x += a[i]; y += a[i + 1];
        pts.push([x / geo.precision, y / geo.precision]);
      }
      return pts;
    });
  }
  function puntosArco(arcos, id) { return id >= 0 ? arcos[id] : arcos[~id].slice().reverse(); }
  function anillo(arcos, ids) {
    var pts = [];
    ids.forEach(function (id, k) {
      var a = puntosArco(arcos, id);
      Array.prototype.push.apply(pts, k ? a.slice(1) : a);
    });
    return pts;
  }
  function trazo(pts, cerrar) {
    return "M" + pts.map(function (q) { return q[0].toFixed(1) + "," + q[1].toFixed(1); }).join("L") + (cerrar ? "Z" : "");
  }
  function rutaPoligonos(arcos, polys) {
    return polys.map(function (poly) {
      return poly.map(function (r) { return trazo(anillo(arcos, r), true); }).join("");
    }).join("");
  }

  function crearMapa(raiz) {
    raiz.setAttribute("data-listo", "1");
    var datos = JSON.parse(raiz.querySelector("script.mapa-datos").textContent);
    var geo = datos.geometria, cats = datos.categorias, dist = datos.distritos, n = dist.length;
    var arcos = decodificar(geo), W = geo.ancho, H = geo.alto;
    var modo = null, actual = -1, arrastre = null, z = { k: 1, x: 0, y: 0 };

    // ---- Controls: sizing checkboxes and zoom buttons, in one row above the map
    var barra = crear("div", { "class": "mapa-controles" }, raiz);
    var grupo = crear("fieldset", { "class": "mapa-tamano" }, barra);
    crear("legend", null, grupo, "Tamaño de los distritos según");
    var casillas = {};
    Object.keys(datos.controles).forEach(function (k) {
      var lab = crear("label", null, grupo);
      casillas[k] = crear("input", { type: "checkbox" }, lab);
      lab.appendChild(document.createTextNode(datos.controles[k]));
      casillas[k].addEventListener("change", aplicarTamano);
    });
    var cajaZoom = crear("div", { "class": "mapa-zoom", role: "group", "aria-label": "Zoom" }, barra);
    var bMas = crear("button", { type: "button", title: "Acercar", "aria-label": "Acercar" }, cajaZoom, "+");
    var bMenos = crear("button", { type: "button", title: "Alejar", "aria-label": "Alejar" }, cajaZoom, "−");
    var bTodo = crear("button", { type: "button", title: "Mostrar el mapa completo" }, cajaZoom, "Ver todo");

    // ---- Legend (hover or focus an entry to pick out its districts). An entry shows
    // its number of districts, or `texto_n` when the data gives one (e.g. with a percentage).
    var conValores = cats.some(function (c) { return c.texto_n; });
    var leyenda = crear("ul", { "class": "mapa-leyenda" + (conValores ? " con-valores" : "") }, raiz);
    cats.forEach(function (c, k) {
      var b = crear("button", {
        type: "button", "class": "mapa-leyenda-item" + (c.n ? "" : " vacio"),
        "aria-label": c.etiqueta + ": " + (c.texto_n || c.n + (c.n === 1 ? " distrito" : " distritos"))
      }, crear("li", null, leyenda));
      crear("span", { "class": "mapa-muestra" }, b).style.background = c.color;
      crear("span", null, b, c.etiqueta);
      crear("span", { "class": "mapa-leyenda-n" }, b, c.texto_n || String(c.n));
      b.addEventListener("pointerenter", function () { destacar(k); });
      b.addEventListener("pointerleave", function () { destacar(null); });
      b.addEventListener("focus", function () { destacar(k); });
      b.addEventListener("blur", function () { destacar(null); });
    });
    if (datos.nota_leyenda) crear("p", { "class": "mapa-nota mapa-nota-leyenda" }, raiz, datos.nota_leyenda);

    // ---- Map
    var marco = crear("div", { "class": "mapa-marco" }, raiz);
    var lienzo = svg("svg", { viewBox: "0 0 " + W + " " + H, "class": "mapa-svg", role: "group", "aria-label": datos.titulo }, marco);
    var vista = svg("g", null, lienzo);
    var contorno = geo.contorno.map(function (r) { return trazo(anillo(arcos, r), true); }).join("");
    svg("path", { "class": "mapa-fondo", d: contorno }, vista);
    var capa = svg("g", null, vista);
    svg("path", { "class": "mapa-lineas-dep", d: geo.lineas_dep.map(function (i) { return trazo(arcos[i], false); }).join("") }, vista);
    svg("path", { "class": "mapa-borde", d: contorno }, vista);
    var resalte = svg("path", { "class": "mapa-resalte", visibility: "hidden" }, vista);
    var tip = crear("div", { "class": "mapa-tooltip", role: "tooltip", hidden: "" }, marco);

    var caminos = new Array(n);
    geo.orden.forEach(function (i) {  // largest first, so small districts stay on top
      var d = dist[i];
      var p = svg("path", {
        "class": "mapa-distrito", d: rutaPoligonos(arcos, geo.distritos[i]), "data-i": i,
        tabindex: "0", role: "img", "aria-label": d.n + ", " + d.d + ": " + cats[d.c].etiqueta
      }, capa);
      p.style.fill = cats[d.c].color;
      caminos[i] = p;
    });

    var nota = crear("p", { "class": "mapa-nota" }, raiz);
    crear("p", { "class": "mapa-nota" }, raiz, datos.ayuda);

    // ---- Sizing: each district is scaled about its centroid and moved
    function transformacion(i) {
      var c = geo.centros[i], t = modo ? datos.tamanos[modo][i] : [c[0], c[1], 1];
      return "translate(" + t[0] + "px," + t[1] + "px) scale(" + t[2] + ") translate(" + (-c[0]) + "px," + (-c[1]) + "px)";
    }
    function aplicarTamano() {
      var v = casillas.votos && casillas.votos.checked, e = casillas.nep && casillas.nep.checked;
      modo = v && e ? "ambos" : v ? "votos" : e ? "nep" : null;
      raiz.classList.toggle("dimensionado", !!modo);
      for (var i = 0; i < n; i++) caminos[i].style.transform = transformacion(i);
      ocultar();
      nota.textContent = datos.notas[modo || "geo"];
    }

    // ---- Tooltip
    // Optional table with one row per list (datos.detalle, d.p): each row is [label, level, values
    // for each year in turn]; level 1 rows are indented under the level 0 row above them (e.g. the
    // opposition's total).
    function tablaListas(filas, padre) {
      var cols = datos.detalle.columnas, m = cols.length;
      var inicio = function (j) { return j >= m && j % m === 0 ? { "class": "tip-inicio" } : {}; };  // a year's first column
      var t = crear("table", { "class": "tip-tabla tip-listas" }, padre);
      var cabeza = crear("thead", null, t);
      var anios = crear("tr", { "class": "tip-anios" }, cabeza);
      crear("td", null, anios);
      datos.anios.forEach(function (a, k) {
        var th = crear("th", inicio(k * m), anios, a);
        th.setAttribute("scope", "colgroup");
        th.setAttribute("colspan", m);
      });
      var sub = crear("tr", null, cabeza);
      crear("th", { scope: "col" }, sub, datos.detalle.etiqueta);
      datos.anios.forEach(function (a, k) {
        cols.forEach(function (c, j) { crear("th", inicio(k * m + j), sub, c).setAttribute("scope", "col"); });
      });
      var cuerpo = crear("tbody", null, t);
      filas.forEach(function (f) {
        var tr = crear("tr", { "class": "nivel-" + f[1] }, cuerpo);
        crear("th", { scope: "row" }, tr, f[0]);
        f.slice(2).forEach(function (v, j) { crear("td", inicio(j), tr, v); });
      });
    }
    // `partir` (optional): the tooltip gets two columns, with the first `partir` list rows under
    // the summary and the rest beside them
    function llenarTip(i, partir) {
      var d = dist[i], c = cats[d.c], listas = datos.detalle && d.p && d.p.length ? d.p : null;
      while (tip.firstChild) tip.removeChild(tip.firstChild);
      tip.classList.toggle("tip-doble", !!partir);
      var col = partir ? crear("div", { "class": "tip-col" }, tip) : tip;
      crear("div", { "class": "tip-titulo" }, col, d.n);
      crear("div", { "class": "tip-sub" }, col, d.d);
      var fila = crear("div", { "class": "tip-cat" }, col);
      crear("span", { "class": "tip-clave" }, fila).style.background = c.color;
      crear("span", null, fila, c.etiqueta);
      (d.l || []).forEach(function (par) {
        crear("strong", null, crear("div", { "class": "tip-linea" }, col, par[0] + ": "), par[1]);
      });
      var t = crear("table", { "class": "tip-tabla" }, col);
      var cab = crear("tr", null, crear("thead", null, t));
      crear("th", null, cab, "");
      datos.anios.forEach(function (a) { crear("th", { scope: "col" }, cab, a); });
      var cuerpo = crear("tbody", null, t);
      datos.filas.forEach(function (etiqueta, j) {
        var tr = crear("tr", null, cuerpo);
        crear("th", { scope: "row" }, tr, etiqueta);
        d.v.forEach(function (v) { crear("td", null, tr, v[j]); });
      });
      if (listas) {
        tablaListas(partir ? listas.slice(0, partir) : listas, col);
        if (partir) tablaListas(listas.slice(partir), crear("div", { "class": "tip-col" }, tip));
      }
    }
    // A tooltip taller than the window: its list rows go into two columns of about the same height
    function partirTip(i) {
      var filas = tip.querySelectorAll(".tip-listas tbody tr"), n = filas.length;
      if (n < 8) return;
      var primera = filas[0].getBoundingClientRect();
      var alto = (filas[n - 1].getBoundingClientRect().bottom - primera.top) / n;             // one row
      var encima = primera.top - tip.firstChild.getBoundingClientRect().top;                    // all above the first row
      var cabeza = tip.querySelector(".tip-listas thead").getBoundingClientRect().height;
      var k = Math.round((cabeza + n * alto - encima) / (2 * alto));  // encima + k rows = cabeza + (n - k) rows
      if (k >= 1 && k < n) llenarTip(i, k);
    }
    function mostrar(i, x, y) {  // x, y: client coordinates to place the tooltip near
      if (i !== actual) {
        actual = i;
        llenarTip(i);
        resalte.setAttribute("d", caminos[i].getAttribute("d"));
        resalte.style.transform = transformacion(i);
        resalte.setAttribute("visibility", "visible");
      }
      tip.hidden = false;
      tip.style.left = tip.style.top = "0px";  // measured where it has the map's whole width
      // Beside the pointer: below it or, without room in the window, above it. One that fits
      // neither way goes as low as the window allows, its top edge always in view. It stays
      // within the map's width.
      var r = marco.getBoundingClientRect();
      var techo = 8 - r.top, piso = window.innerHeight - r.top - 8;  // window edges (less 8px), in map coordinates
      if (tip.offsetHeight > piso - techo && !tip.classList.contains("tip-doble")) partirTip(i);
      var w = tip.offsetWidth, h = tip.offsetHeight;
      var izq = x - r.left + 16, arr = y - r.top + 16;
      if (izq + w > r.width) izq = x - r.left - w - 16;
      if (arr + h > piso) arr = y - r.top - h - 16;
      if (arr < techo) arr = Math.max(techo, piso - h);
      tip.style.left = Math.max(0, Math.min(izq, r.width - w)) + "px";
      tip.style.top = arr + "px";
    }
    function ocultar() {
      tip.hidden = true;
      resalte.setAttribute("visibility", "hidden");
      actual = -1;
    }
    function indice(t) {
      var v = t && t.getAttribute ? t.getAttribute("data-i") : null;
      return v == null ? -1 : +v;
    }
    function destacar(k) {
      for (var i = 0; i < n; i++) caminos[i].classList.toggle("atenuado", k != null && dist[i].c !== k);
    }
    capa.addEventListener("pointermove", function (ev) {
      if (arrastre && arrastre.movido) return;
      var i = indice(ev.target);
      if (i >= 0) mostrar(i, ev.clientX, ev.clientY);
    });
    capa.addEventListener("pointerleave", function () { if (!arrastre) ocultar(); });
    capa.addEventListener("focusin", function (ev) {
      var i = indice(ev.target);
      if (i < 0) return;
      var b = ev.target.getBoundingClientRect();
      mostrar(i, b.left + b.width / 2, b.top + b.height / 2);
    });
    capa.addEventListener("focusout", ocultar);

    // ---- Zoom and pan
    function aplicarZoom() {
      z.k = Math.max(1, Math.min(ZOOM_MAX, z.k));
      z.x = Math.min(0, Math.max(W - W * z.k, z.x));
      z.y = Math.min(0, Math.max(H - H * z.k, z.y));
      vista.setAttribute("transform", "translate(" + z.x + "," + z.y + ") scale(" + z.k + ")");
      raiz.classList.toggle("con-zoom", z.k > 1);
      bMenos.disabled = bTodo.disabled = z.k === 1;
      bMas.disabled = z.k >= ZOOM_MAX;
    }
    function zoomEn(f, px, py) {  // px, py in map units: the point that stays still
      var k = Math.max(1, Math.min(ZOOM_MAX, z.k * f)), r = k / z.k;
      z.x = px - (px - z.x) * r;
      z.y = py - (py - z.y) * r;
      z.k = k;
      ocultar();
      aplicarZoom();
    }
    function enMapa(ev) {
      return new DOMPoint(ev.clientX, ev.clientY).matrixTransform(lienzo.getScreenCTM().inverse());
    }
    bMas.addEventListener("click", function () { zoomEn(1.6, W / 2, H / 2); });
    bMenos.addEventListener("click", function () { zoomEn(1 / 1.6, W / 2, H / 2); });
    bTodo.addEventListener("click", function () { z = { k: 1, x: 0, y: 0 }; ocultar(); aplicarZoom(); });
    lienzo.addEventListener("dblclick", function (ev) {
      var p = enMapa(ev);
      zoomEn(ev.shiftKey ? 0.5 : 2, p.x, p.y);
    });
    lienzo.addEventListener("wheel", function (ev) {
      if (!(ev.ctrlKey || ev.metaKey)) return;  // plain scrolling keeps scrolling the page
      ev.preventDefault();
      var p = enMapa(ev);
      zoomEn(Math.exp(-ev.deltaY * 0.0025), p.x, p.y);
    }, { passive: false });
    lienzo.addEventListener("pointerdown", function (ev) {
      if (ev.pointerType !== "mouse") {  // touch: a tap shows the district, a tap elsewhere hides it
        var i = indice(ev.target);
        if (i >= 0) mostrar(i, ev.clientX, ev.clientY); else ocultar();
      }
      if (z.k === 1 || ev.button !== 0) return;
      arrastre = { x: ev.clientX, y: ev.clientY, zx: z.x, zy: z.y, movido: false, id: ev.pointerId };
    });
    lienzo.addEventListener("pointermove", function (ev) {
      if (!arrastre) return;
      var esc = lienzo.getScreenCTM().a;  // screen pixels per map unit
      var dx = ev.clientX - arrastre.x, dy = ev.clientY - arrastre.y;
      if (!arrastre.movido && Math.hypot(dx, dy) > 3) {
        arrastre.movido = true;
        lienzo.setPointerCapture(arrastre.id);
        raiz.classList.add("arrastrando");
        ocultar();
      }
      if (arrastre.movido) {
        z.x = arrastre.zx + dx / esc;
        z.y = arrastre.zy + dy / esc;
        aplicarZoom();
      }
    });
    function soltar() {
      if (!arrastre) return;
      if (arrastre.movido && lienzo.hasPointerCapture(arrastre.id)) lienzo.releasePointerCapture(arrastre.id);
      arrastre = null;
      raiz.classList.remove("arrastrando");
    }
    lienzo.addEventListener("pointerup", soltar);
    lienzo.addEventListener("pointercancel", soltar);

    // ---- Table view: the same information without the map, built when first opened
    var detalle = crear("details", { "class": "mapa-tabla" }, raiz);
    crear("summary", null, detalle, "Vista de tabla (" + datos.tabla.filas.length + " distritos)");
    detalle.addEventListener("toggle", function construir() {
      detalle.removeEventListener("toggle", construir);
      var tabla = crear("table", null, crear("div", { "class": "mapa-tabla-scroll" }, detalle));
      var cab = crear("tr", null, crear("thead", null, tabla));
      datos.tabla.columnas.forEach(function (c) { crear("th", { scope: "col" }, cab, c); });
      var cuerpo = crear("tbody", null, tabla);
      datos.tabla.filas.forEach(function (f, r) {
        var tr = crear("tr", null, cuerpo);
        f.forEach(function (v, j) {
          var td = crear("td", datos.tabla.numericas.indexOf(j) >= 0 ? { "class": "num" } : null, tr);
          if (j === datos.tabla.col_categoria) {
            crear("span", { "class": "tip-clave" }, td).style.background = cats[datos.tabla.categoria[r]].color;
          }
          td.appendChild(document.createTextNode(v));
        });
      });
    });

    aplicarTamano();
    aplicarZoom();
    // Turn transitions on only after the first frame, so the map does not animate in
    requestAnimationFrame(function () { requestAnimationFrame(function () { raiz.classList.add("animar"); }); });
  }

  function iniciarTodos() {
    Array.prototype.forEach.call(document.querySelectorAll(".mapa-distritos:not([data-listo])"), crearMapa);
  }
  window.MapaDistritos = { iniciarTodos: iniciarTodos };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciarTodos);
  iniciarTodos();
})();
