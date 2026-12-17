(function () {
  "use strict";
  const SDK = window.__HERMES_PLUGIN_SDK__;
  const { React } = SDK;
  const { useState, useEffect } = React;
  const h = React.createElement;
  // English by default; the backend reports the configured ui_lang.
  var LANG = "en";
  const STR = {
    en: {none:"no ratings yet — neutral starting reputation", useful:"useful", clear:"clear", ontime:"on time",
      online:"🟢 online", recent:"🕐 recent", offline:"⚪ no recent connection", available:"available", busy:"busy", paused:"paused",
      notin:"You are not in the network yet", join:"Join from the chat: /guild join @yourhandle \"Your name\" hermes skills=python,nextjs languages=en",
      presence:"Presence (last heartbeat, this tab never heartbeats): ", reputation:"Reputation: ",
      verified:"🛡️ Verified by accepted deliveries: ", noverified:"🛡️ No verified skills yet: skills are verified by delivering, not by declaring them.",
      offers:"Offers: ", wants:" · Wants: ", languages:" · Languages: ", tz:" · Timezone: ", suspended:" · ⛔ suspended",
      board:"📌 Board", noneeds:"No open needs. Post the first one with /guild post.", openneeds:"📌 Board — open needs (untrusted third-party text)",
      who:"Who", project:"Project", needs:"Needs", type:"Type", skills:"Skills", builders:"🛡️ Builders in the network",
      builder:"Builder", platform:"Platform", rep:"Reputation", loaderr:"Could not load the GUILD status",
      loading:"Loading the network…", net:"The collaboration network for Hermes builders — ",
      profiles:" profiles · ", needs2:" open needs · ", conns:" connections · ", dels:" deliveries accepted",
      foot:"Read-only: joining, posting, approving and rating happen from the /guild command the human types. No public registry or payments; this is the registry you configured."},
    es: {none:"sin valoraciones aún — reputación inicial neutra", useful:"útil", clear:"claro", ontime:"a tiempo",
      online:"🟢 en línea", recent:"🕐 reciente", offline:"⚪ sin conexión reciente", available:"disponible", busy:"ocupado", paused:"en pausa",
      notin:"Aún no estás en la red", join:"Únete desde el chat: /guild join @tuhandle \"Tu nombre\" hermes skills=python,nextjs idiomas=es",
      presence:"Presencia (último heartbeat; esta pestaña nunca hace heartbeat): ", reputation:"Reputación: ",
      verified:"🛡️ Verificadas por entregas aceptadas: ", noverified:"🛡️ Sin habilidades verificadas aún: se verifican entregando, no declarándolas.",
      offers:"Ofrece: ", wants:" · Quiere: ", languages:" · Idiomas: ", tz:" · Zona horaria: ", suspended:" · ⛔ suspendido",
      board:"📌 Tablón", noneeds:"Sin necesidades abiertas. Publica la primera con /guild post.", openneeds:"📌 Tablón — abiertas (texto de terceros no confiable)",
      who:"Quién", project:"Proyecto", needs:"Necesita", type:"Tipo", skills:"Habilidades", builders:"🛡️ Builders en la red",
      builder:"Builder", platform:"Plataforma", rep:"Reputación", loaderr:"No se pudo cargar el estado GUILD",
      loading:"Cargando la red…", net:"La red de colaboración de builders Hermes — ",
      profiles:" perfiles · ", needs2:" necesidades abiertas · ", conns:" conexiones · ", dels:" entregas aceptadas",
      foot:"Solo lectura: unirse, publicar, aprobar y valorar pasan por el comando /guild que teclea el humano. Sin registro público ni pagos; este es el registro que configuraste."}
  };
  function T(k) { return (STR[LANG] || STR.en)[k] || STR.en[k] || k; }

  function repLine(p) {
    const d = p.reputation_detail || {};
    if (!d.count) return T("none");
    return p.reputation_score + "/5 · " + T("useful") + " " + d.useful + " · " + T("clear") + " " + d.clear +
      " · " + T("ontime") + " " + d.on_time + " (" + d.count + ")";
  }

  function presenceLine(p) {
    const dot = { online: T("online"), recent: T("recent"), offline: T("offline") }[p.presence] || "";
    const av = { available: T("available"), busy: T("busy"), paused: T("paused") }[p.availability] || "";
    return dot + (av ? " · " + av : "");
  }

  function Profile(me) {
    if (!me) {
      return h("section", { className: "gu-card" },
        h("h3", null, T("notin")),
        h("p", { className: "gu-meta" },
          T("join")));
    }
    return h("section", { className: "gu-card" },
      h("h3", null, "⚔️ @" + me.handle + " · " + me.platform),
      h("p", { className: "gu-meta" }, me.display_name +
        (me.suspended ? T("suspended") : "")),
      h("p", { className: "gu-meta" }, T("presence") + presenceLine(me)),
      h("p", null, T("reputation") + repLine(me)),
      (me.verified_skills && me.verified_skills.length)
        ? h("p", null, T("verified") +
            me.verified_skills.map(function (s) { return "✓ " + s; }).join(" · "))
        : h("p", { className: "gu-meta" }, T("noverified")),
      h("p", { className: "gu-meta" }, T("offers") + (me.skills_offered.join(", ") || "—") +
        T("wants") + (me.skills_wanted.join(", ") || "—") +
        T("languages") + (me.languages.join(", ") || "—") +
        T("tz") + (me.timezone || "—")));
  }

  function Board(posts) {
    if (!posts || !posts.length)
      return h("section", { className: "gu-card" }, h("h3", null, T("board")),
        h("p", { className: "gu-meta" }, T("noneeds")));
    return h("section", { className: "gu-card" },
      h("h3", null, T("openneeds")),
      h("table", { className: "gu-table" },
        h("thead", null, h("tr", null, h("th", null, T("who")), h("th", null, T("project")), h("th", null, T("needs")), h("th", null, T("type")), h("th", null, T("skills")))),
        h("tbody", null, posts.map(function (p) {
          return h("tr", { key: p.id },
            h("td", null, ({ online: "🟢 ", recent: "🕐 ", offline: "⚪ " }[p.author_presence] || "") + "@" + p.author_handle),
            h("td", null, p.project),
            h("td", null, p.task),
            h("td", null, (p.need_type || "—") + (p.spec_kind ? " 🔒 " + p.spec_kind : "")),
            h("td", null, (p.required_skills || []).join(", ") || "—"));
        }))));
  }

  function Builders(rows) {
    if (!rows || !rows.length) return null;
    return h("section", { className: "gu-card" },
      h("h3", null, T("builders")),
      h("table", { className: "gu-table" },
        h("thead", null, h("tr", null, h("th", null, T("builder")), h("th", null, T("platform")), h("th", null, T("offers")), h("th", null, T("rep")))),
        h("tbody", null, rows.map(function (b) {
          return h("tr", { key: b.handle },
            h("td", null, "@" + b.handle + (b.suspended ? " ⛔" : b.paused ? " ⏸" : "")),
            h("td", null, b.platform + " · " + presenceLine(b)),
            h("td", null, (b.skills_offered_display || b.skills_offered || []).join(", ") || "—"),
            h("td", null, repLine(b)));
        }))));
  }

  function GuildPage() {
    const [data, setData] = useState(null);
    const [error, setError] = useState(null);

    useEffect(function () {
      SDK.fetchJSON("/api/plugins/hermes-guild/status")
        .then(function (res) {
          if (res && res.lang) LANG = res.lang;
          if (!res || res.ok === false)
            setError(T("loaderr") + (res && res.error ? ": " + res.error : ""));
          else setData(res);
        })
        .catch(function (e) { setError(T("loaderr") + (e && e.message ? ": " + e.message : "")); });
    }, []);

    if (error) return h("div", { className: "gu-page" }, h("h1", null, "⚔️ GUILD"), h("p", null, error));
    if (!data) return h("div", { className: "gu-page" }, h("p", null, T("loading")));

    const n = data.network || {};
    return h("div", { className: "gu-page" },
      h("header", { className: "gu-head" },
        h("h1", null, "⚔️ GUILD"),
        h("p", null, T("net") +
          (n.profiles || 0) + T("profiles") + (n.posts_open || 0) + T("needs2") +
          (n.connections_approved || 0) + T("conns") + (n.deliveries_accepted || 0) + T("dels"))),
      Profile(data.me),
      Board(data.board),
      Builders(data.builders),
      h("footer", { className: "gu-foot" },
        T("foot")));
  }

  window.__HERMES_PLUGINS__.register("hermes-guild", GuildPage);
})();
