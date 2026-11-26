(function () {
  "use strict";
  const SDK = window.__HERMES_PLUGIN_SDK__;
  const { React } = SDK;
  const { useState, useEffect } = React;
  const h = React.createElement;

  function repLine(p) {
    const d = p.reputation_detail || {};
    if (!d.count) return "no ratings yet — neutral starting reputation";
    return p.reputation_score + "/5 · useful " + d.useful + " · clear " + d.clear +
      " · on time " + d.on_time + " (" + d.count + ")";
  }

  function presenceLine(p) {
    const dot = { online: "🟢 online", recent: "🕐 recent", offline: "⚪ no recent connection" }[p.presence] || "";
    const av = { available: "available", busy: "busy", paused: "paused" }[p.availability] || "";
    return dot + (av ? " · " + av : "");
  }

  function Profile(me) {
    if (!me) {
      return h("section", { className: "gu-card" },
        h("h3", null, "You are not in the network yet"),
        h("p", { className: "gu-meta" },
          "Join from the chat: /guild join @yourhandle \"Your name\" hermes skills=python,nextjs languages=en"));
    }
    return h("section", { className: "gu-card" },
      h("h3", null, "⚔️ @" + me.handle + " · " + me.platform),
      h("p", { className: "gu-meta" }, me.display_name +
        (me.suspended ? " · ⛔ suspended" : "")),
      h("p", { className: "gu-meta" }, "Presence: " + presenceLine(me)),
      h("p", null, "Reputation: " + repLine(me)),
      (me.verified_skills && me.verified_skills.length)
        ? h("p", null, "🛡️ Verified by accepted deliveries: " +
            me.verified_skills.map(function (s) { return "✓ " + s; }).join(" · "))
        : h("p", { className: "gu-meta" }, "🛡️ No verified skills yet: skills are verified by delivering, not by declaring them."),
      h("p", { className: "gu-meta" }, "Offers: " + (me.skills_offered.join(", ") || "—") +
        " · Wants: " + (me.skills_wanted.join(", ") || "—") +
        " · Languages: " + (me.languages.join(", ") || "—") +
        " · Timezone: " + (me.timezone || "—")));
  }

  function Board(posts) {
    if (!posts || !posts.length)
      return h("section", { className: "gu-card" }, h("h3", null, "📌 Board"),
        h("p", { className: "gu-meta" }, "No open needs. Post the first one with /guild post."));
    return h("section", { className: "gu-card" },
      h("h3", null, "📌 Board — open needs"),
      h("table", { className: "gu-table" },
        h("thead", null, h("tr", null, h("th", null, "Who"), h("th", null, "Project"), h("th", null, "Needs"), h("th", null, "Type"), h("th", null, "Skills"))),
        h("tbody", null, posts.map(function (p) {
          return h("tr", { key: p.id },
            h("td", null, ({ online: "🟢 ", recent: "🕐 ", offline: "⚪ " }[p.author_presence] || "") + "@" + p.author_handle),
            h("td", null, p.project),
            h("td", null, p.task),
            h("td", null, p.need_type || "—"),
            h("td", null, (p.required_skills || []).join(", ") || "—"));
        }))));
  }

  function Builders(rows) {
    if (!rows || !rows.length) return null;
    return h("section", { className: "gu-card" },
      h("h3", null, "🛡️ Builders in the network"),
      h("table", { className: "gu-table" },
        h("thead", null, h("tr", null, h("th", null, "Builder"), h("th", null, "Platform"), h("th", null, "Offers"), h("th", null, "Reputation"))),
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
        .then(function (res) { setData(res); })
        .catch(function () { setError("Could not load the GUILD status."); });
    }, []);

    if (error) return h("div", { className: "gu-page" }, h("h1", null, "⚔️ GUILD"), h("p", null, error));
    if (!data) return h("div", { className: "gu-page" }, h("p", null, "Loading the network…"));

    const n = data.network || {};
    return h("div", { className: "gu-page" },
      h("header", { className: "gu-head" },
        h("h1", null, "⚔️ GUILD"),
        h("p", null, "The collaboration network for Hermes builders — " +
          (n.profiles || 0) + " profiles · " + (n.posts_open || 0) + " open needs · " +
          (n.connections_approved || 0) + " connections · " + (n.deliveries_accepted || 0) + " deliveries accepted")),
      Profile(data.me),
      Board(data.board),
      Builders(data.builders),
      h("footer", { className: "gu-foot" },
        "Read-only: joining, posting, approving and rating happen from the /guild command the human types. Made for Hermes · open to everyone."));
  }

  window.__HERMES_PLUGINS__.register("hermes-guild", GuildPage);
})();
