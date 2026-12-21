/*
 * Cronkeeper card for Home Assistant dashboards.
 *
 * Served by the integration and loaded on every dashboard: no resource to add.
 * Data comes from the websocket commands cronkeeper/overview and
 * cronkeeper/crontab. No build step and no dependency: plain custom elements.
 */

const CARD_VERSION = "1.0.0";

// Texts of the card, in English and French (the same keys: checked by the tests).
const STRINGS = /* i18n:start */ {
  "en": {
    "card_name": "Cronkeeper",
    "card_description": "Scripts and probes watched by Cronkeeper: status, runs over 24 hours or 7 days, statistics and the crontab of each folder.",
    "default_title": "Scheduled jobs",
    "all_good": "All good",
    "problems": "{count} problem(s)",
    "loading": "Loading…",
    "not_loaded": "Cronkeeper is not set up, or not loaded.",
    "error": "Could not read Cronkeeper: {error}",
    "nothing": "Nothing to show.",
    "nothing_problems": "No problem right now.",
    "period_24h": "24 h",
    "period_7d": "7 days",
    "problems_only": "Problems only",
    "crontab": "Crontab",
    "crontab_title": "Crontab of {folder}",
    "crontab_none": "No folder of scripts.",
    "layout_system": "System (/etc/crontab)",
    "layout_user": "User (crontab -e)",
    "copy": "Copy",
    "copied": "Copied",
    "close": "Close",
    "last": "Last {when}",
    "never": "Never run",
    "next": "next {when}",
    "running_for": "Running for {duration}",
    "rate": "{rate} % over {days} d",
    "availability": "{rate} % available over {days} d",
    "average": "avg {duration}",
    "missed": "{count} missed",
    "no_host": "No host",
    "no_tag": "No tag",
    "probes_group": "Probes",
    "all": "All",
    "expected": "Expected: {text}",
    "late_period": "Late",
    "down_period": "Down",
    "now": "now",
    "status_ok": "OK",
    "status_running": "Running",
    "status_late": "Late",
    "status_failed": "Failed",
    "status_partial": "Partial",
    "status_too_long": "Too long",
    "status_paused": "Paused",
    "status_retired": "Removed",
    "status_unknown": "Never seen",
    "status_down": "Down",
    "outcome_ok": "Success",
    "outcome_partial": "Partial",
    "outcome_failure": "Failure",
    "outcome_skipped": "Nothing to do",
    "acknowledged": "acknowledged",
    "editor_title": "Title",
    "editor_entry": "Cronkeeper entry",
    "editor_group_by": "Group by",
    "editor_period": "Timeline",
    "editor_problems_only": "Show only problems",
    "editor_show_probes": "Show the probes",
    "editor_show_timeline": "Show the timeline",
    "editor_show_stats": "Show the statistics",
    "group_host": "Host",
    "group_tag": "Tag",
    "group_folder": "Folder",
    "group_none": "No grouping"
  },
  "fr": {
    "card_name": "Cronkeeper",
    "card_description": "Scripts et sondes surveillés par Cronkeeper : état, exécutions sur 24 heures ou 7 jours, statistiques et crontab de chaque dossier.",
    "default_title": "Tâches planifiées",
    "all_good": "Tout va bien",
    "problems": "{count} problème(s)",
    "loading": "Chargement…",
    "not_loaded": "Cronkeeper n'est pas configuré, ou pas chargé.",
    "error": "Impossible de lire Cronkeeper : {error}",
    "nothing": "Rien à afficher.",
    "nothing_problems": "Aucun problème en ce moment.",
    "period_24h": "24 h",
    "period_7d": "7 jours",
    "problems_only": "Problèmes seulement",
    "crontab": "Crontab",
    "crontab_title": "Crontab de {folder}",
    "crontab_none": "Aucun dossier de scripts.",
    "layout_system": "Système (/etc/crontab)",
    "layout_user": "Utilisateur (crontab -e)",
    "copy": "Copier",
    "copied": "Copié",
    "close": "Fermer",
    "last": "Dernière {when}",
    "never": "Jamais lancé",
    "next": "prochaine {when}",
    "running_for": "En cours depuis {duration}",
    "rate": "{rate} % sur {days} j",
    "availability": "{rate} % disponible sur {days} j",
    "average": "moy. {duration}",
    "missed": "{count} manquée(s)",
    "no_host": "Sans hôte",
    "no_tag": "Sans étiquette",
    "probes_group": "Sondes",
    "all": "Tout",
    "expected": "Attendu : {text}",
    "late_period": "En retard",
    "down_period": "En panne",
    "now": "maintenant",
    "status_ok": "OK",
    "status_running": "En cours",
    "status_late": "En retard",
    "status_failed": "Échec",
    "status_partial": "Partiel",
    "status_too_long": "Trop long",
    "status_paused": "En pause",
    "status_retired": "Retiré",
    "status_unknown": "Jamais vu",
    "status_down": "En panne",
    "outcome_ok": "Réussite",
    "outcome_partial": "Partiel",
    "outcome_failure": "Échec",
    "outcome_skipped": "Rien à faire",
    "acknowledged": "pris en compte",
    "editor_title": "Titre",
    "editor_entry": "Entrée Cronkeeper",
    "editor_group_by": "Grouper par",
    "editor_period": "Frise",
    "editor_problems_only": "N'afficher que les problèmes",
    "editor_show_probes": "Afficher les sondes",
    "editor_show_timeline": "Afficher la frise",
    "editor_show_stats": "Afficher les statistiques",
    "group_host": "Hôte",
    "group_tag": "Étiquette",
    "group_folder": "Dossier",
    "group_none": "Sans regroupement"
  }
} /* i18n:end */;

const PERIODS = { "24h": 24, "7d": 168 };
const GROUPS = ["host", "tag", "folder", "none"];
const DEFAULTS = {
  group_by: "host",
  period: "24h",
  problems_only: false,
  show_probes: true,
  show_timeline: true,
  show_stats: true,
};
const REFRESH_MS = 5 * 60 * 1000; // Fetch again at least this often.
const TICK_MS = 60 * 1000; // Move the timelines on.
const DEBOUNCE_MS = 1500; // Wait after a change of state before fetching.
const PROBLEM_STATUSES = ["late", "failed", "partial", "too_long", "down"];

function languageOf(hass) {
  const lang = (hass && ((hass.locale && hass.locale.language) || hass.language)) || "";
  return lang.toLowerCase().startsWith("fr") ? "fr" : "en";
}

function currentLanguage() {
  const root = document.querySelector("home-assistant");
  return languageOf(root && root.hass) || "en";
}

function translate(lang, key, values) {
  const table = STRINGS[lang] || STRINGS.en;
  let text = table[key] !== undefined ? table[key] : STRINGS.en[key] !== undefined ? STRINGS.en[key] : key;
  if (values) {
    for (const [name, value] of Object.entries(values)) {
      text = text.split(`{${name}}`).join(String(value));
    }
  }
  return text;
}

function esc(value) {
  return String(value === null || value === undefined ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatDuration(seconds, lang) {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "";
  const s = Math.round(seconds);
  if (s < 60) return `${seconds < 10 ? Math.round(seconds * 10) / 10 : s} s`;
  if (s < 3600) {
    const rest = s % 60;
    return rest ? `${Math.floor(s / 60)} min ${rest} s` : `${s / 60} min`;
  }
  if (s < 86400) {
    const minutes = Math.floor((s % 3600) / 60);
    return `${Math.floor(s / 3600)} h ${String(minutes).padStart(2, "0")}`;
  }
  const unit = lang === "fr" ? "j" : "d";
  return `${Math.floor(s / 86400)} ${unit} ${Math.floor((s % 86400) / 3600)} h`;
}

function formatMs(ms) {
  if (ms === null || ms === undefined) return "";
  return ms >= 1000 ? `${Math.round(ms / 100) / 10} s` : `${Math.round(ms)} ms`;
}

function relative(iso, now, lang) {
  if (!iso) return "";
  const diff = (new Date(iso).getTime() - now) / 1000;
  const abs = Math.abs(diff);
  const format = new Intl.RelativeTimeFormat(lang, { numeric: "auto" });
  if (abs < 60) return format.format(Math.round(diff), "second");
  if (abs < 3600) return format.format(Math.round(diff / 60), "minute");
  if (abs < 86400) return format.format(Math.round(diff / 3600), "hour");
  return format.format(Math.round(diff / 86400), "day");
}

function clock(ms, lang, withDay) {
  const options = { hour: "2-digit", minute: "2-digit" };
  if (withDay) Object.assign(options, { weekday: "short", day: "numeric" });
  return new Intl.DateTimeFormat(lang, options).format(new Date(ms));
}

class CronkeeperCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._error = null;
    this._period = null;
    this._problemsOnly = null;
    this._dialog = null;
    this._signature = "";
    this._fetching = false;
    this._shadowListener = (event) => this._onClick(event);
    this._keyListener = (event) => {
      if (event.key === "Escape" && this._dialog) this._closeDialog();
    };
  }

  static getStubConfig() {
    return {};
  }

  static getConfigForm() {
    const lang = currentLanguage();
    const t = (key) => translate(lang, key);
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        { name: "entry", selector: { config_entry: { integration: "cronkeeper" } } },
        {
          type: "grid",
          name: "",
          schema: [
            {
              name: "group_by",
              selector: {
                select: {
                  mode: "dropdown",
                  options: GROUPS.map((value) => ({ value, label: t(`group_${value}`) })),
                },
              },
            },
            {
              name: "period",
              selector: {
                select: {
                  mode: "dropdown",
                  options: Object.keys(PERIODS).map((value) => ({ value, label: t(`period_${value}`) })),
                },
              },
            },
          ],
        },
        { name: "problems_only", selector: { boolean: {} } },
        { name: "show_probes", selector: { boolean: {} } },
        { name: "show_timeline", selector: { boolean: {} } },
        { name: "show_stats", selector: { boolean: {} } },
      ],
      computeLabel: (schema) => t(`editor_${schema.name}`),
    };
  }

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid configuration");
    if (config.group_by && !GROUPS.includes(config.group_by)) {
      throw new Error(`group_by: one of ${GROUPS.join(", ")}`);
    }
    if (config.period && !(config.period in PERIODS)) {
      throw new Error(`period: one of ${Object.keys(PERIODS).join(", ")}`);
    }
    const previous = this._config;
    this._config = { ...DEFAULTS, ...config };
    this._period = this._config.period;
    this._problemsOnly = this._config.problems_only;
    if (previous && (previous.entry !== this._config.entry)) this._data = null;
    if (this._hass) this._fetch();
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._fetch();
      return;
    }
    const signature = this._stateSignature();
    if (signature !== this._signature) {
      this._signature = signature;
      clearTimeout(this._debounce);
      this._debounce = setTimeout(() => this._fetch(), DEBOUNCE_MS);
    }
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    this.shadowRoot.addEventListener("click", this._shadowListener);
    window.addEventListener("keydown", this._keyListener);
    this._tick = setInterval(() => this._render(), TICK_MS);
    this._refresh = setInterval(() => this._fetch(), REFRESH_MS);
    if (this._hass && this._config) this._fetch();
  }

  disconnectedCallback() {
    this.shadowRoot.removeEventListener("click", this._shadowListener);
    window.removeEventListener("keydown", this._keyListener);
    clearInterval(this._tick);
    clearInterval(this._refresh);
    clearTimeout(this._debounce);
  }

  getCardSize() {
    const items = this._visibleItems().length;
    return 2 + Math.ceil(items * (this._config && this._config.show_timeline ? 1.5 : 1));
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  // --- Data ---------------------------------------------------------------------------------

  _lang() {
    return languageOf(this._hass);
  }

  _t(key, values) {
    return translate(this._lang(), key, values);
  }

  _stateSignature() {
    if (!this._data || !this._hass) return "";
    return this._data.items
      .map((item) => {
        const state = item.entity_id && this._hass.states[item.entity_id];
        return state ? `${state.state}@${state.last_updated}` : "";
      })
      .join("|");
  }

  async _fetch() {
    if (!this._hass || !this._config) return;
    if (this._fetching) {
      this._again = true; // The period changed meanwhile: fetch again once done.
      return;
    }
    this._fetching = true;
    this._again = false;
    try {
      const message = { type: "cronkeeper/overview", hours: PERIODS[this._period] || 24 };
      if (this._config.entry) message.entry_id = this._config.entry;
      this._data = await this._hass.callWS(message);
      this._error = null;
      this._signature = this._stateSignature();
    } catch (err) {
      this._error = err && err.code === "not_loaded" ? "not_loaded" : (err && err.message) || String(err);
    } finally {
      this._fetching = false;
    }
    this._render();
    if (this._again) this._fetch();
  }

  async _fetchCrontab(folder) {
    const message = { type: "cronkeeper/crontab" };
    if (this._config.entry) message.entry_id = this._config.entry;
    try {
      const result = await this._hass.callWS(message);
      if (!this._dialog) return; // Closed meanwhile.
      const known = result.folders.some((item) => item.id === folder);
      this._dialog = { ...this._dialog, folders: result.folders, folder: known ? folder : result.folders[0] && result.folders[0].id };
    } catch (err) {
      if (!this._dialog) return;
      this._dialog = { ...this._dialog, folders: [], error: (err && err.message) || String(err) };
    }
    this._renderDialog();
  }

  _visibleItems() {
    if (!this._data) return [];
    return this._data.items.filter(
      (item) =>
        (this._config.show_probes || item.kind !== "probe") &&
        (!this._problemsOnly || item.problem),
    );
  }

  // --- Events -------------------------------------------------------------------------------

  _onClick(event) {
    const target = event.composedPath().find((node) => node.dataset && node.dataset.action);
    if (!target) return;
    const { action } = target.dataset;
    event.stopPropagation();
    if (action === "period") {
      this._period = target.dataset.value;
      this._fetch();
    } else if (action === "problems") {
      this._problemsOnly = !this._problemsOnly;
      this._render();
    } else if (action === "more-info" && target.dataset.entity) {
      this.dispatchEvent(
        new CustomEvent("hass-more-info", {
          detail: { entityId: target.dataset.entity },
          bubbles: true,
          composed: true,
        }),
      );
    } else if (action === "crontab") {
      this._dialog = { layout: "system", folder: target.dataset.folder || null, folders: null, copied: false };
      this._renderDialog();
      this._fetchCrontab(target.dataset.folder);
    } else if (action === "crontab-folder") {
      this._dialog = { ...this._dialog, folder: target.dataset.folder, copied: false };
      this._renderDialog();
    } else if (action === "crontab-layout") {
      this._dialog = { ...this._dialog, layout: target.dataset.value, copied: false };
      this._renderDialog();
    } else if (action === "copy") {
      this._copy();
    } else if (action === "close") {
      this._closeDialog();
    }
  }

  _closeDialog() {
    this._dialog = null;
    this._renderDialog();
  }

  async _copy() {
    const text = this._crontabText();
    try {
      await navigator.clipboard.writeText(text);
    } catch (_err) {
      // Without the clipboard API (page not served over HTTPS): select the text instead.
      const pre = this.shadowRoot.querySelector("pre");
      if (pre) {
        const range = document.createRange();
        range.selectNodeContents(pre);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      }
      return;
    }
    this._dialog = { ...this._dialog, copied: true };
    this._renderDialog();
  }

  _crontabText() {
    const dialog = this._dialog;
    if (!dialog || !dialog.folders) return "";
    const folder = dialog.folders.find((item) => item.id === dialog.folder) || dialog.folders[0];
    return folder ? folder.text[dialog.layout] : "";
  }

  // --- Rendering ----------------------------------------------------------------------------

  _render() {
    if (!this._config) return;
    const lang = this._lang();
    let body;
    if (this._error) {
      body = `<div class="message">${esc(this._error === "not_loaded" ? this._t("not_loaded") : this._t("error", { error: this._error }))}</div>`;
    } else if (!this._data) {
      body = `<div class="message">${esc(this._t("loading"))}</div>`;
    } else {
      body = this._renderBody(lang);
    }
    const title = this._config.title !== undefined ? this._config.title : this._t("default_title");
    this._skeleton();
    this._card.innerHTML = `
        <div class="header">
          <div class="title">${esc(title)}</div>
          ${this._renderSummary()}
        </div>
        ${this._data ? this._renderControls() : ""}
        ${body}`;
  }

  _skeleton() {
    if (this._card) return;
    // The dialog has its own container: refreshing the card leaves it (and its scroll) alone.
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card></ha-card><div class="dialog-root"></div>`;
    this._card = this.shadowRoot.querySelector("ha-card");
    this._dialogRoot = this.shadowRoot.querySelector(".dialog-root");
  }

  _renderDialog() {
    this._skeleton();
    this._dialogRoot.innerHTML = this._dialog ? this._dialogHtml() : "";
  }

  _renderSummary() {
    if (!this._data) return "";
    const problems = this._data.items.filter((item) => item.problem).length;
    const cls = problems ? "chip bad" : "chip good";
    const text = problems ? this._t("problems", { count: problems }) : this._t("all_good");
    return `<span class="${cls}">${esc(text)}</span>`;
  }

  _renderControls() {
    const periods = Object.keys(PERIODS)
      .map(
        (value) =>
          `<button class="seg ${value === this._period ? "on" : ""}" data-action="period" data-value="${value}">${esc(this._t(`period_${value}`))}</button>`,
      )
      .join("");
    const crontab = this._data.folders.length
      ? `<button class="btn" data-action="crontab"><ha-icon icon="mdi:file-clock-outline"></ha-icon>${esc(this._t("crontab"))}</button>`
      : "";
    return `
      <div class="controls">
        <div class="segs">${periods}</div>
        <button class="btn toggle ${this._problemsOnly ? "on" : ""}" data-action="problems">
          <ha-icon icon="mdi:alert-circle-outline"></ha-icon>${esc(this._t("problems_only"))}
        </button>
        <span class="spacer"></span>
        ${crontab}
      </div>`;
  }

  _groups(items) {
    const by = this._config.group_by;
    const groups = new Map();
    const add = (key, label, item, folder) => {
      if (!groups.has(key)) groups.set(key, { label, items: [], folder });
      groups.get(key).items.push(item);
    };
    for (const item of items) {
      if (by === "host") {
        add(`h:${item.host || ""}`, item.host || this._t("no_host"), item);
      } else if (by === "tag") {
        if (!item.tags.length) add("t:", this._t("no_tag"), item);
        for (const tag of item.tags) add(`t:${tag}`, tag, item);
      } else if (by === "folder") {
        if (item.folder) add(`f:${item.folder}`, item.folder_title, item, item.folder);
        else add("f:", this._t("probes_group"), item);
      } else {
        add("all", "", item);
      }
    }
    return [...groups.entries()]
      .sort(([a, ga], [b, gb]) => {
        const emptyA = a.endsWith(":") ? 1 : 0;
        const emptyB = b.endsWith(":") ? 1 : 0;
        return emptyA - emptyB || ga.label.localeCompare(gb.label);
      })
      .map(([, group]) => group);
  }

  _renderBody(lang) {
    const items = this._visibleItems();
    if (!items.length) {
      return `<div class="message">${esc(this._t(this._problemsOnly ? "nothing_problems" : "nothing"))}</div>`;
    }
    const now = Date.now();
    const since = new Date(this._data.since).getTime();
    const end = Math.max(now, new Date(this._data.now).getTime());
    const order = (item) => (item.problem ? 0 : 1);
    const groups = this._groups(items)
      .map((group) => {
        const rows = [...group.items]
          .sort((a, b) => order(a) - order(b) || a.title.localeCompare(b.title))
          .map((item) => this._renderRow(item, lang, now, since, end))
          .join("");
        const crontab = group.folder
          ? `<button class="btn small" data-action="crontab" data-folder="${esc(group.folder)}"><ha-icon icon="mdi:file-clock-outline"></ha-icon>${esc(this._t("crontab"))}</button>`
          : "";
        const heading = group.label
          ? `<div class="group"><span>${esc(group.label)}</span><span class="count">${group.items.length}</span><span class="spacer"></span>${crontab}</div>`
          : "";
        return `<section>${heading}${rows}</section>`;
      })
      .join("");
    return `${this._config.show_timeline ? this._renderAxis(lang, since, end) : ""}<div class="list">${groups}</div>`;
  }

  _renderAxis(lang, since, end) {
    const span = end - since;
    const withDay = span > 30 * 3600 * 1000;
    const marks = [0.25, 0.5, 0.75]
      .map((share) => `<span style="left:${share * 100}%">${esc(clock(since + span * share, lang, withDay))}</span>`)
      .join("");
    return `<div class="axis"><div class="axis-inner">${marks}<span class="end">${esc(this._t("now"))}</span></div></div>`;
  }

  _renderRow(item, lang, now, since, end) {
    const status = item.status;
    const isProbe = item.kind === "probe";
    const tooltip = [item.description, item.expected ? this._t("expected", { text: item.expected }) : null, item.message]
      .filter(Boolean)
      .join("\n");
    const details = [];
    if (item.running_since) {
      details.push(this._t("running_for", { duration: formatDuration((now - new Date(item.running_since).getTime()) / 1000, lang) }));
    } else if (item.last_run) {
      details.push(this._t("last", { when: relative(item.last_run, now, lang) }));
    } else {
      details.push(this._t("never"));
    }
    if (item.next_run && status !== "paused") {
      details.push(this._t("next", { when: relative(item.next_run, now, lang) }));
    }
    if (this._config.show_stats && item.stats) {
      const stats = item.stats;
      if (stats.rate !== null && stats.rate !== undefined) {
        const rate = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(stats.rate);
        details.push(this._t(isProbe ? "availability" : "rate", { rate, days: stats.days }));
      }
      if (stats.average !== null && stats.average !== undefined) {
        details.push(this._t("average", { duration: isProbe ? formatMs(stats.average) : formatDuration(stats.average, lang) }));
      }
      if (stats.missed) details.push(this._t("missed", { count: stats.missed }));
    }
    const badge = `<span class="badge s-${esc(status)}">${esc(this._t(`status_${status}`))}${item.acknowledged ? ` · ${esc(this._t("acknowledged"))}` : ""}</span>`;
    const timeline = this._config.show_timeline ? this._renderTimeline(item, lang, now, since, end) : "";
    const clickable = item.entity_id ? `data-action="more-info" data-entity="${esc(item.entity_id)}"` : "";
    return `
      <div class="row ${item.problem ? "problem" : ""}" ${clickable}>
        <span class="dot s-${esc(status)}"></span>
        <div class="main">
          <div class="line1">
            <span class="name" title="${esc(tooltip)}">${isProbe ? '<ha-icon class="kind" icon="mdi:radar"></ha-icon>' : ""}${esc(item.title)}</span>
            ${badge}
          </div>
          <div class="line2">${details.map(esc).join(" · ")}</div>
          ${timeline}
        </div>
      </div>`;
  }

  _renderTimeline(item, lang, now, since, end) {
    const span = end - since;
    const pos = (ms) => Math.max(0, Math.min(100, ((ms - since) / span) * 100));
    const withDay = span > 30 * 3600 * 1000;
    const parts = [];
    for (const [start, stop, kind] of item.periods || []) {
      const from = pos(start * 1000);
      const to = pos(stop === null ? end : stop * 1000);
      const label = this._t(kind === "down" ? "down_period" : "late_period");
      const text = `${label} · ${clock(start * 1000, lang, withDay)} → ${stop === null ? this._t("now") : clock(stop * 1000, lang, withDay)}`;
      parts.push(`<span class="period ${kind === "down" ? "down" : "late"}" style="left:${from}%;width:${Math.max(to - from, 0.4)}%" title="${esc(text)}"></span>`);
    }
    for (const [stop, duration, outcome] of item.runs || []) {
      const finish = stop * 1000;
      const begin = finish - (duration || 0) * 1000;
      const from = pos(begin);
      const width = Math.max(pos(finish) - from, 0);
      const text = `${this._t(`outcome_${outcome}`)} · ${clock(finish, lang, withDay)}${duration !== null ? ` · ${formatDuration(duration, lang)}` : ""}`;
      parts.push(`<span class="run o-${esc(outcome)}" style="left:${from}%;width:${width}%" title="${esc(text)}"></span>`);
    }
    if (item.running_since) {
      const from = pos(new Date(item.running_since).getTime());
      parts.push(`<span class="run o-running" style="left:${from}%;width:${Math.max(pos(now) - from, 0)}%"></span>`);
    }
    return `<div class="timeline">${parts.join("")}</div>`;
  }

  _dialogHtml() {
    const dialog = this._dialog;
    let content;
    if (!dialog.folders) {
      content = `<div class="message">${esc(this._t("loading"))}</div>`;
    } else if (dialog.error) {
      content = `<div class="message">${esc(this._t("error", { error: dialog.error }))}</div>`;
    } else if (!dialog.folders.length) {
      content = `<div class="message">${esc(this._t("crontab_none"))}</div>`;
    } else {
      const tabs = dialog.folders.length > 1
        ? `<div class="segs">${dialog.folders
            .map((folder) => `<button class="seg ${folder.id === dialog.folder ? "on" : ""}" data-action="crontab-folder" data-folder="${esc(folder.id)}">${esc(folder.title)}</button>`)
            .join("")}</div>`
        : "";
      const layouts = ["system", "user"]
        .map((value) => `<button class="seg ${value === dialog.layout ? "on" : ""}" data-action="crontab-layout" data-value="${value}">${esc(this._t(`layout_${value}`))}</button>`)
        .join("");
      content = `
        ${tabs}
        <div class="controls"><div class="segs">${layouts}</div><span class="spacer"></span>
          <button class="btn" data-action="copy"><ha-icon icon="${dialog.copied ? "mdi:check" : "mdi:content-copy"}"></ha-icon>${esc(this._t(dialog.copied ? "copied" : "copy"))}</button>
        </div>
        <pre>${esc(this._crontabText())}</pre>`;
    }
    const current = dialog.folders && dialog.folders.find((folder) => folder.id === dialog.folder);
    const heading = current ? this._t("crontab_title", { folder: current.title }) : this._t("crontab");
    return `
      <div class="overlay" data-action="close">
        <div class="dialog" role="dialog" aria-modal="true" data-action="none">
          <div class="dialog-header">
            <div class="title">${esc(heading)}</div>
            <button class="icon" data-action="close" title="${esc(this._t("close"))}"><ha-icon icon="mdi:close"></ha-icon></button>
          </div>
          ${content}
        </div>
      </div>`;
  }
}

const STYLE = `
  :host { display: block; }
  ha-card { padding: 12px 16px 16px; }
  .header { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
  .title { font-size: 1.2em; font-weight: 500; flex: 1; color: var(--primary-text-color); }
  .chip { border-radius: 12px; padding: 2px 10px; font-size: 0.85em; font-weight: 500; white-space: nowrap; }
  .chip.good { background: rgba(var(--rgb-success-color, 67, 160, 71), 0.15); color: var(--success-color, #43a047); }
  .chip.bad { background: rgba(var(--rgb-error-color, 219, 68, 55), 0.15); color: var(--error-color, #db4437); }
  .controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
  .spacer { flex: 1; }
  .segs { display: inline-flex; border: 1px solid var(--divider-color); border-radius: 16px; overflow: hidden; flex-wrap: wrap; }
  button { font: inherit; color: var(--primary-text-color); background: none; border: none; cursor: pointer; }
  .seg { padding: 4px 12px; font-size: 0.85em; }
  .seg.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .btn { display: inline-flex; align-items: center; gap: 4px; padding: 4px 10px; font-size: 0.85em;
    border: 1px solid var(--divider-color); border-radius: 16px; }
  .btn.on { border-color: var(--primary-color); color: var(--primary-color); }
  .btn.small { padding: 2px 8px; font-size: 0.8em; }
  .btn ha-icon, .icon ha-icon { --mdc-icon-size: 16px; }
  .icon { padding: 4px; border-radius: 50%; }
  .message { padding: 16px 0; color: var(--secondary-text-color); text-align: center; }
  .axis { padding-left: 22px; }
  .axis-inner { position: relative; height: 14px; font-size: 0.7em; color: var(--secondary-text-color); }
  .axis-inner span { position: absolute; transform: translateX(-50%); white-space: nowrap; }
  .axis-inner span.end { right: 0; transform: none; }
  .group { display: flex; align-items: center; gap: 6px; margin: 10px 0 2px; font-size: 0.8em; font-weight: 500;
    text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
  .group .count { background: var(--secondary-background-color, rgba(127,127,127,0.15)); border-radius: 8px; padding: 0 6px; }
  .row { display: flex; gap: 10px; padding: 6px 4px; border-radius: 8px; cursor: pointer; }
  .row:hover { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .dot { width: 12px; height: 12px; border-radius: 50%; margin-top: 4px; flex: none; }
  .main { flex: 1; min-width: 0; }
  .line1 { display: flex; align-items: center; gap: 8px; }
  .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--primary-text-color); }
  .name .kind { --mdc-icon-size: 14px; margin-right: 4px; color: var(--secondary-text-color); vertical-align: -2px; }
  .badge { font-size: 0.75em; padding: 1px 8px; border-radius: 10px; white-space: nowrap; color: #fff; }
  .line2 { font-size: 0.8em; color: var(--secondary-text-color); margin-top: 1px; }
  .timeline { position: relative; height: 12px; margin-top: 4px; border-radius: 3px; overflow: hidden;
    background: var(--secondary-background-color, rgba(127,127,127,0.12)); }
  .timeline span { position: absolute; top: 0; bottom: 0; }
  .run { min-width: 2px; border-radius: 1px; }
  .period.late { background: repeating-linear-gradient(135deg, var(--warning-color, #ffa600) 0 3px, transparent 3px 6px); opacity: 0.8; }
  .period.down { background: repeating-linear-gradient(135deg, var(--error-color, #db4437) 0 3px, transparent 3px 6px); opacity: 0.8; }
  .s-ok, .o-ok { background: var(--success-color, #43a047); }
  .s-running, .o-running { background: var(--info-color, #039be5); }
  .s-late, .s-partial, .o-partial { background: var(--warning-color, #ffa600); }
  .s-failed, .s-too_long, .s-down, .o-failure { background: var(--error-color, #db4437); }
  .s-paused, .s-retired, .s-unknown, .o-skipped { background: var(--disabled-color, #9e9e9e); }
  .o-running { animation: pulse 2s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: 0.5; } }
  .overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.5); z-index: 10; display: flex;
    align-items: center; justify-content: center; padding: 16px; }
  .dialog { background: var(--card-background-color, var(--ha-card-background, #fff)); color: var(--primary-text-color);
    border-radius: var(--ha-card-border-radius, 12px); padding: 16px; width: min(900px, 100%); max-height: 90vh;
    display: flex; flex-direction: column; gap: 8px; box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3); cursor: default; }
  .dialog-header { display: flex; align-items: center; }
  .dialog > .segs, .dialog .controls { align-self: stretch; }
  .dialog > .segs { align-self: flex-start; }
  pre { margin: 0; padding: 12px; overflow: auto; flex: 1; font-size: 0.85em; line-height: 1.45;
    background: var(--code-editor-background-color, var(--secondary-background-color, rgba(127,127,127,0.1)));
    border-radius: 8px; user-select: text; white-space: pre; }
`;

if (!customElements.get("cronkeeper-card")) {
  customElements.define("cronkeeper-card", CronkeeperCard);
  window.customCards = window.customCards || [];
  const lang = currentLanguage();
  window.customCards.push({
    type: "cronkeeper-card",
    name: translate(lang, "card_name"),
    description: translate(lang, "card_description"),
    preview: true,
    documentationURL: "https://github.com/lunarok/ha-cronkeeper/blob/main/docs/en/guide.md#dashboard-card",
  });
  console.info(`%c CRONKEEPER-CARD %c ${CARD_VERSION} `, "color:#fff;background:#3f51b5", "");
}
