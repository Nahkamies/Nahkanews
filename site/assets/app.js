/* Nahkanews — kevyt selain. Ei riippuvuuksia, ei seurantaa. */

const PAGE_SIZE = 9;
const SAVED_KEY = "nahkanews:saved:v1";
const THEME_KEY = "nahkanews:theme";
const SCROLL_FEED_KEY = "nahkanews:scroll-feed";
const DEFAULT_TITLE = "Nahkanews – uutiset ilman klikkiotsikoita";
const DEFAULT_DESCRIPTION = "Nahkanews tiivistää päivän uutiset selkeiksi jutuiksi ja näyttää, lähteisiin ja taustoihin. Kevyt, staattinen uutiskooste.";
const ARTICLE_ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,120}$/;
const BLOG_SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{0,100}$/;
const SVG_NS = "http://www.w3.org/2000/svg";
const SITE_BASE = new URL("/", window.location.origin);

const ICON_PATHS = {
  arrow: ["M5 12h14", "M13 6l6 6-6 6"],
  external: ["M8 16 16 8", "M9 8h7v7"],
  bookmark: ["M6 4.5h12v15l-6-3.8-6 3.8z"],
  copy: [
    "M9.5 14.5 14.5 9.5",
    "M8.2 16.7l-1.5 1.5a3.1 3.1 0 0 1-4.4-4.4l2.8-2.8a3.1 3.1 0 0 1 4.4 0",
    "M15.8 7.3l1.5-1.5a3.1 3.1 0 0 1 4.4 4.4l-2.8 2.8a3.1 3.1 0 0 1-4.4 0",
  ],
  chevron: ["m6 9 6 6 6-6"],
};

const DATE_FORMAT = new Intl.DateTimeFormat("fi-FI", {
  day: "numeric",
  month: "long",
  year: "numeric",
});
const SHORT_DATE_FORMAT = new Intl.DateTimeFormat("fi-FI", {
  day: "numeric",
  month: "numeric",
  year: "numeric",
});
const DATE_TIME_FORMAT = new Intl.DateTimeFormat("fi-FI", {
  day: "numeric",
  month: "numeric",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const FULL_DATE_TIME_FORMAT = new Intl.DateTimeFormat("fi-FI", {
  day: "numeric",
  month: "long",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const state = {
  index: null,
  articles: [],
  byId: new Map(),
  indexError: null,
  saved: new Set(),
  detailCache: new Map(),
  blog: null,
  blogError: null,
  blogPromise: null,
  quiz: null,
  quizError: null,
  quizPromise: null,
  quizRun: null,
  filters: { query: "", category: "all", sort: "newest", limit: PAGE_SIZE },
  route: null,
  routeVersion: 0,
  homeScrollY: null,
  focusOnRoute: false,
  toastTimer: 0,
  searchTimer: 0,
};

let initialSkeletonMarkup = "";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, rawValue] of Object.entries(attributes || {})) {
    if (rawValue === false || rawValue === null || rawValue === undefined) continue;
    if (key === "class") {
      node.className = String(rawValue);
    } else if (key === "text") {
      node.textContent = String(rawValue);
    } else if (key === "dataset") {
      for (const [dataKey, dataValue] of Object.entries(rawValue)) {
        if (dataValue !== null && dataValue !== undefined) {
          node.dataset[dataKey] = String(dataValue);
        }
      }
    } else if (key === "on") {
      for (const [eventName, handler] of Object.entries(rawValue)) {
        node.addEventListener(eventName, handler);
      }
    } else {
      node.setAttribute(key, rawValue === true ? "" : String(rawValue));
    }
  }
  appendChildren(node, children);
  return node;
}

function appendChildren(parent, children) {
  for (const child of children.flat(Infinity)) {
    if (child === false || child === null || child === undefined) continue;
    parent.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

function icon(name, options = {}) {
  const paths = ICON_PATHS[name] || [];
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  if (options.class) svg.setAttribute("class", options.class);
  if (options.size) {
    svg.setAttribute("width", String(options.size));
    svg.setAttribute("height", String(options.size));
  }
  for (const d of paths) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

/* --------------------------------------------------------------------------
   Small utilities
   -------------------------------------------------------------------------- */

function asText(value, fallback = "") {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number") return String(value);
  return fallback;
}

function normalizeText(value) {
  return String(value ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

function pluralJuttu(count) {
  return count === 1 ? "1 juttu" : `${count} juttua`;
}

function pluralLahde(count) {
  return count === 1 ? "1 lähde" : `${count} lähdettä`;
}

function safeExternalUrl(value) {
  if (typeof value !== "string" || !value.trim()) return "";
  try {
    const parsed = new URL(value.trim(), window.location.href);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
  } catch (error) {
    return "";
  }
}

function externalHost(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch (error) {
    return "";
  }
}

function parseDate(value) {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  const text = asText(value);
  if (!text) return null;
  // Date-only values are calendar dates, not UTC instants. Parsing them as
  // local midnight avoids showing the previous day in western time zones.
  let date = /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T00:00:00`) : new Date(text);
  return Number.isNaN(date.getTime()) ? null : date;
}

function articleTimestamp(entry) {
  const date =
    parseDate(entry?.published_at) ||
    parseDate(entry?.date) ||
    parseDate(entry?.created_at);
  return date ? date.getTime() : 0;
}

function createdTimestamp(entry) {
  const date = parseDate(entry?.created_at);
  return date ? date.getTime() : 0;
}

function formatDate(value) {
  const date = parseDate(value);
  return date ? DATE_FORMAT.format(date) : "";
}

function formatDateTime(value) {
  const date = parseDate(value);
  return date ? DATE_TIME_FORMAT.format(date) : "";
}

function formatPublicationDate(entry, { short = false } = {}) {
  const dateValue = asText(entry?.date);
  const timeValue = asText(entry?.time);
  if (dateValue) {
    const date = parseDate(dateValue);
    if (date) {
      const dateLabel = (short ? SHORT_DATE_FORMAT : DATE_FORMAT).format(date);
      return timeValue
        ? `${dateLabel} klo ${timeValue.replace(":", ".")}`
        : dateLabel;
    }
  }
  const publishedValue = asText(entry?.published_at);
  if (publishedValue) {
    const date = parseDate(publishedValue);
    if (date) {
      const dateLabel = (short ? SHORT_DATE_FORMAT : DATE_FORMAT).format(date);
      const timeLabel = `${String(date.getHours()).padStart(2, "0")}:${String(
        date.getMinutes()
      ).padStart(2, "0")}`.replace(":", ".");
      return `${dateLabel} klo ${timeLabel}`;
    }
  }
  return "";
}

function publicationDatetime(entry) {
  const dateValue = asText(entry?.date);
  const timeValue = asText(entry?.time);
  if (dateValue) return timeValue ? `${dateValue}T${timeValue}:00` : dateValue;
  return asText(entry?.published_at) || "";
}

function formatUpdated(value) {
  const date = parseDate(value);
  return date ? FULL_DATE_TIME_FORMAT.format(date) : "";
}

function formatSourceStamp(source) {
  const dateText = asText(source?.date);
  const timeText = asText(source?.time);
  if (dateText) {
    const date = parseDate(`${dateText}T${timeText || "00:00"}:00`);
    if (date) {
      return timeText ? DATE_TIME_FORMAT.format(date) : DATE_FORMAT.format(date);
    }
  }
  if (source?.published_at) {
    const stamp = formatDateTime(source.published_at);
    if (stamp) return stamp;
  }
  return "";
}

function readingTimeLabel(text) {
  const words = asText(text).split(/\s+/).filter(Boolean).length;
  return `${Math.max(1, Math.ceil(words / 180))} min luku`;
}

function articleHref(id) {
  return `/juttu/${encodeURIComponent(id)}`;
}

function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function scrollInstantly(top) {
  // CSS scroll-behavior: smooth also applies to window.scrollTo(). Route
  // changes and restored positions should jump, while in-page links may still
  // animate smoothly.
  const root = document.documentElement;
  const previous = root.style.scrollBehavior;
  root.style.scrollBehavior = "auto";
  window.scrollTo(0, top);
  root.style.scrollBehavior = previous;
}

function focusRouteTarget(target) {
  if (!state.focusOnRoute) return;
  const node = (target ? document.querySelector(target) : null) || $("#main");
  state.focusOnRoute = false;
  if (node) node.focus({ preventScroll: true });
}

function setMeta(title, description) {
  document.title = title;
  const desc = $('meta[name="description"]');
  if (desc) desc.setAttribute("content", description);
  const ogTitle = $('meta[property="og:title"]');
  if (ogTitle) ogTitle.setAttribute("content", title);
  const ogDesc = $('meta[property="og:description"]');
  if (ogDesc) ogDesc.setAttribute("content", description);
}

/* --------------------------------------------------------------------------
   Local storage, theme, bookmarks and toast
   -------------------------------------------------------------------------- */

function readSaved() {
  try {
    const raw = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
    if (!Array.isArray(raw)) return new Set();
    return new Set(raw.filter((id) => typeof id === "string" && ARTICLE_ID_PATTERN.test(id)));
  } catch (error) {
    return new Set();
  }
}

function persistSaved() {
  try {
    localStorage.setItem(SAVED_KEY, JSON.stringify(Array.from(state.saved)));
    return true;
  } catch (error) {
    return false;
  }
}

function visibleSavedCount() {
  if (!state.index) return state.saved.size;
  let count = 0;
  for (const id of state.saved) {
    if (state.byId.has(id)) count += 1;
  }
  return count;
}

function updateSavedCount() {
  const count = visibleSavedCount();
  for (const badge of $$("[data-saved-count]")) {
    badge.textContent = String(count);
    badge.hidden = count === 0;
  }
}

function currentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function syncThemeUi() {
  const dark = currentTheme() === "dark";
  const button = $("#theme-toggle");
  if (button) {
    const label = dark ? "Vaihda vaaleaan teemaan" : "Vaihda tummaan teemaan";
    button.setAttribute("aria-label", label);
    button.title = label;
  }
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", dark ? "#101712" : "#f3efe5");
}

function toggleTheme() {
  const next = currentTheme() === "dark" ? "light" : "dark";
  if (next === "dark") {
    document.documentElement.dataset.theme = "dark";
  } else {
    document.documentElement.dataset.theme = "light";
  }
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch (error) {
    /* The theme still applies for this page view. */
  }
  syncThemeUi();
  showToast(next === "dark" ? "Tumma teema käytössä." : "Vaalea teema käytössä.");
}

function showToast(message) {
  const toast = $("#toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("is-visible");
  window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => {
    toast.classList.remove("is-visible");
  }, 2700);
}

function updateBookmarkButton(button) {
  const id = button.dataset.bookmark || "";
  const title = button.dataset.title || "";
  const saved = id !== "" && state.saved.has(id);
  button.setAttribute("aria-pressed", saved ? "true" : "false");
  button.setAttribute(
    "aria-label",
    saved ? `Poista tallennuksista: ${title}` : `Tallenna juttu: ${title}`
  );
  button.title = saved ? "Poista tallennuksista" : "Tallenna juttu";
  const label = button.querySelector("[data-bookmark-label]");
  if (label) label.textContent = saved ? "Tallennettu" : "Tallenna";
}

function syncBookmarkButtons(id) {
  for (const button of $$(`[data-bookmark="${id}"]`)) updateBookmarkButton(button);
}

function toggleSaved(id) {
  if (!ARTICLE_ID_PATTERN.test(id)) return;
  let message;
  if (state.saved.has(id)) {
    state.saved.delete(id);
    message = "Juttu poistettiin tallennuksista.";
  } else {
    state.saved.add(id);
    message = "Juttu tallennettiin tähän selaimeen.";
  }
  if (!persistSaved()) {
    message = "Tallennus ei ole käytettävissä tässä selaimessa.";
  }
  updateSavedCount();
  syncBookmarkButtons(id);
  if (state.route?.name === "saved") renderSaved();
  showToast(message);
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (error) {
    /* Try the older fallback below. */
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    return copied;
  } catch (error) {
    return false;
  }
}

function currentShareUrl() {
  if (state.route?.name !== "article") return window.location.href;
  return new URL(articleHref(state.route.id), SITE_BASE).href;
}

async function copyCurrentLink() {
  const copied = await copyText(currentShareUrl());
  showToast(copied ? "Linkki kopioitu leikepöydälle." : "Linkin kopiointi ei onnistunut. Kopioi osoite selaimen osoiteriviltä.");
}

/* --------------------------------------------------------------------------
   Index data
   -------------------------------------------------------------------------- */

function validEntry(entry) {
  if (!entry || typeof entry !== "object") return false;
  if (typeof entry.id !== "string" || !ARTICLE_ID_PATTERN.test(entry.id)) return false;
  if (typeof entry.title !== "string" || !entry.title.trim()) return false;
  return true;
}

function normalizeEntry(entry) {
  return {
    ...entry,
    title: asText(entry.title),
    summary: asText(entry.summary),
    category: asText(entry.category, "Tuntematon") || "Tuntematon",
    source_names: Array.isArray(entry.source_names)
      ? entry.source_names.map((name) => asText(name)).filter(Boolean)
      : [],
    source_count: Number.isFinite(Number(entry.source_count))
      ? Math.max(1, Number(entry.source_count))
      : 1,
  };
}

function sortEntries(entries, mode) {
  const list = entries.slice();
  const newest = (a, b) =>
    articleTimestamp(b) - articleTimestamp(a) ||
    createdTimestamp(b) - createdTimestamp(a) ||
    a.title.localeCompare(b.title, "fi");
  if (mode === "oldest") {
    list.sort(
      (a, b) =>
        articleTimestamp(a) - articleTimestamp(b) ||
        createdTimestamp(a) - createdTimestamp(b) ||
        a.title.localeCompare(b.title, "fi")
    );
  } else if (mode === "sources") {
    list.sort((a, b) => b.source_count - a.source_count || newest(a, b));
  } else {
    list.sort(newest);
  }
  return list;
}

async function fetchIndex() {
  const response = await fetch(new URL("data/index.json", SITE_BASE), {
    cache: "no-cache",
  });
  if (!response.ok) throw new Error(`Indeksin lataus epäonnistui (HTTP ${response.status}).`);
  const payload = await response.json();
  if (!payload || !Array.isArray(payload.articles)) {
    throw new Error("Indeksin muoto oli odottamaton.");
  }
  return payload;
}

async function loadIndex() {
  try {
    const payload = await fetchIndex();
    const entries = payload.articles.filter(validEntry).map(normalizeEntry);
    state.articles = sortEntries(entries, "newest");
    state.byId = new Map(state.articles.map((entry) => [entry.id, entry]));
    state.index = payload;
    state.indexError = null;
    return true;
  } catch (error) {
    state.indexError = error;
    return false;
  }
}

function renderLatest() {
  const list = $("#latest-list");
  const updated = $("#last-updated");
  const total = $("#total-count");
  if (!list) return;
  list.replaceChildren();
  if (!state.index) {
    list.append(el("li", { class: "latest-placeholder", text: "Tuoreimmat eivät ole nyt saatavilla." }));
    if (updated) updated.textContent = "–";
    if (total) total.textContent = "";
    return;
  }
  const top = state.articles.slice(0, 3);
  if (top.length === 0) {
    list.append(el("li", { class: "latest-placeholder", text: "Ensimmäiset jutut odottavat vielä julkaisua." }));
  }
  top.forEach((entry, index) => {
    const meta = [entry.category, formatPublicationDate(entry, { short: true })]
      .filter(Boolean)
      .join(" · ");
    list.append(
      el(
        "li",
        { class: "latest-item" },
        el(
          "a",
          { href: articleHref(entry.id), "aria-label": entry.title },
          el("span", { class: "latest-num", text: String(index + 1).padStart(2, "0") }),
          el(
            "span",
            {},
            el("span", { class: "latest-title", text: entry.title }),
            el("span", { class: "latest-meta", text: meta || "Tuore juttu" })
          )
        )
      )
    );
  });
  const stamp = formatUpdated(state.index.generated_at);
  if (updated) updated.textContent = stamp ? `Päivitetty ${stamp}` : "Päivitetty äskettäin";
  if (total) total.textContent = pluralJuttu(state.articles.length);
}

function categoryCounts() {
  const counts = new Map();
  for (const entry of state.articles) {
    counts.set(entry.category, (counts.get(entry.category) || 0) + 1);
  }
  return Array.from(counts.entries()).sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "fi")
  );
}

function makeChip(value, label, count) {
  const active = state.filters.category === value;
  const button = el(
    "button",
    {
      class: "chip",
      type: "button",
      "aria-pressed": active ? "true" : "false",
      on: {
        click: () => {
          state.filters.category = value;
          state.filters.limit = PAGE_SIZE;
          renderChips();
          renderFeed();
          scrollFeedIfNeeded();
        },
      },
    },
    el("span", { text: label }),
    el("span", { class: "chip-count", text: String(count) })
  );
  return button;
}

function renderChips() {
  const container = $("#category-chips");
  if (!container) return;
  container.replaceChildren();
  if (!state.index) return;
  container.append(makeChip("all", "Kaikki", state.articles.length));
  for (const [category, count] of categoryCounts()) {
    container.append(makeChip(category, category, count));
  }
}

function scrollFeedIfNeeded() {
  const feed = $("#feed");
  if (!feed) return;
  if (feed.getBoundingClientRect().top < -120) {
    feed.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
  }
}

function filterArticles() {
  let list = state.articles.slice();
  const query = normalizeText(state.filters.query);
  if (query) {
    const terms = query.split(/\s+/).filter(Boolean);
    list = list.filter((entry) => {
      const haystack = normalizeText(
        [
          entry.title,
          entry.summary,
          entry.category,
          ...(entry.source_names || []),
          entry.opinion_label || "",
        ].join(" ")
      );
      return terms.every((term) => haystack.includes(term));
    });
  }
  if (state.filters.category !== "all") {
    list = list.filter((entry) => entry.category === state.filters.category);
  }
  return sortEntries(list, state.filters.sort);
}

function makeBookmarkButton(id, title) {
  const button = el("button", {
    class: "bookmark-btn",
    type: "button",
    "data-bookmark": id,
    dataset: { title },
    on: {
      click: (event) => {
        event.stopPropagation();
        toggleSaved(id);
      },
    },
  });
  button.append(icon("bookmark"));
  updateBookmarkButton(button);
  return button;
}

function storyFooter(entry) {
  const count = Number(entry.source_count) || 1;
  const date = formatPublicationDate(entry, { short: true });
  const timestamp = publicationDatetime(entry);
  return el(
    "div",
    { class: "story-footer" },
    el("span", { text: pluralLahde(count) }),
    date ? el("span", { "aria-hidden": "true", text: "·" }) : null,
    date ? el("time", { datetime: timestamp, text: date }) : null,
    el("span", { class: "story-arrow", "aria-hidden": "true", text: "→" })
  );
}

function makeStoryCard(entry, options = {}) {
  const lead = Boolean(options.lead);
  const card = el("article", {
    class: `story-card${lead ? " story-card--lead" : ""}`,
    dataset: lead ? { index: String((options.index || 0) + 1).padStart(2, "0") } : {},
  });
  const categoryLabel = lead ? `Päivän nosto · ${entry.category}` : entry.category;
  const title = el(
    "h3",
    { class: "story-title" },
    el("a", { class: "story-link", href: articleHref(entry.id), text: entry.title })
  );
  const top = el(
    "div",
    { class: "story-top" },
    el("span", { class: "story-category", text: categoryLabel }),
    makeBookmarkButton(entry.id, entry.title)
  );
  const main = el(
    "div",
    { class: lead ? "lead-main" : "story-main" },
    top,
    title,
    el("p", { class: "story-summary", text: entry.summary || "Tiivistelmä ei ole vielä saatavilla." }),
    storyFooter(entry)
  );
  card.append(main);

  if (lead) {
    const names = entry.source_names && entry.source_names.length
      ? entry.source_names
      : [entry.category];
    const uniqueNames = Array.from(new Set(names)).slice(0, 4);
    const sources = el(
      "ul",
      { class: "lead-sources" },
      uniqueNames.map((name) =>
        el(
          "li",
          {},
          el("span", { class: "lead-bullet", "aria-hidden": "true" }),
          el("span", { text: name })
        )
      )
    );
    card.append(
      el(
        "aside",
        { class: "lead-side", "aria-label": "Tiivistelmän lähteet" },
        el("p", { class: "lead-side-label", text: "Tiivistelmä perustuu lähteisiin" }),
        sources,
        el(
          "span",
          { class: "lead-cta" },
          "Lue tiivistelmä",
          icon("arrow")
        )
      )
    );
  }
  return card;
}

function setFeedStatusText(text) {
  const target = $("#result-count");
  if (target) target.textContent = text;
}

function renderFeed() {
  if (!state.index) return;
  const storyGrid = $("#story-grid");
  const emptyState = $("#empty-state");
  const feedError = $("#feed-error");
  const loadMore = $("#load-more");
  const resetButton = $("#reset-filters");
  const emptyClear = $("#empty-clear");
  const query = state.filters.query.trim();
  const category = state.filters.category;
  const active = query !== "" || category !== "all";
  const filtered = filterArticles();

  feedError.hidden = true;
  storyGrid.setAttribute("aria-busy", "false");
  resetButton.hidden = !active;
  const clearSearch = $("#search-clear");
  if (clearSearch) clearSearch.hidden = query === "";

  if (state.articles.length === 0) {
    setFeedStatusText("Ei vielä julkaistuja juttuja.");
    storyGrid.hidden = true;
    loadMore.hidden = true;
    emptyState.hidden = false;
    $("#empty-title").textContent = "Ensimmäiset jutut ovat vielä matkalla.";
    $("#empty-text").textContent =
      "Kun uusia artikkeleita saapuu, tiivistelmät ilmestyvät tänne automaattisesti.";
    emptyClear.hidden = true;
    return;
  }

  if (filtered.length === 0) {
    const suffix =
      query && category !== "all"
        ? ` haulle ”${query}” aiheryhmässä ${category}`
        : query
          ? ` haulle ”${query}”`
          : ` aiheryhmässä ${category}`;
    setFeedStatusText(`0 hakutulosta${suffix}`);
    storyGrid.hidden = true;
    storyGrid.replaceChildren();
    loadMore.hidden = true;
    emptyState.hidden = false;
    emptyClear.hidden = false;
    $("#empty-title").textContent = "Ei osumia.";
    $("#empty-text").textContent = "Kokeile lyhyempää hakusanaa tai poista suodattimia.";
    return;
  }

  emptyState.hidden = true;
  storyGrid.hidden = false;

  let statusText;
  if (query) {
    const resultWord = filtered.length === 1 ? "hakutulos" : "hakutulosta";
    statusText = `${filtered.length} ${resultWord} haulle ”${query}”`;
    if (category !== "all") statusText += ` · ${category}`;
  } else if (category !== "all") {
    statusText = `${pluralJuttu(filtered.length)} · ${category}`;
  } else {
    statusText = `${pluralJuttu(filtered.length)} · ${state.filters.sort === "newest" ? "uusimmat ensin" : state.filters.sort === "oldest" ? "vanhimmat ensin" : "eniten lähteitä"}`;
  }
  setFeedStatusText(statusText);

  const limit = Math.min(filtered.length, Math.max(PAGE_SIZE, state.filters.limit));
  const visible = filtered.slice(0, limit);
  const showLead = !active && state.filters.sort === "newest";
  const fragment = document.createDocumentFragment();
  visible.forEach((entry, index) => {
    fragment.append(makeStoryCard(entry, { lead: showLead && index === 0, index }));
  });
  storyGrid.replaceChildren(fragment);

  const remaining = filtered.length - visible.length;
  loadMore.hidden = remaining <= 0;
  loadMore.textContent = `Näytä lisää juttuja (${remaining})`;
}

function renderSaved() {
  const grid = $("#saved-grid");
  const empty = $("#saved-empty");
  if (!grid || !empty) return;
  grid.replaceChildren();
  if (!state.index) {
    grid.hidden = true;
    empty.hidden = false;
    const title = empty.querySelector("h2");
    const text = empty.querySelector("p:not(.overline)");
    if (title) title.textContent = "Tallennuksia ei saatu ladattua.";
    if (text) text.textContent = "Juttudata ei ole juuri nyt saatavilla. Palaa etusivulle ja yritä myöhemmin uudelleen.";
    return;
  }
  const title = empty.querySelector("h2");
  const text = empty.querySelector("p:not(.overline)");
  if (title) title.textContent = "Ei tallennettuja juttuja.";
  if (text) {
    text.textContent = "Painamalla jutun kirjanmerkkiä se ilmestyy tänne. Tallennukset eivät lähde laitteeltasi.";
  }
  const savedEntries = sortEntries(
    state.articles.filter((entry) => state.saved.has(entry.id)),
    "newest"
  );
  if (savedEntries.length === 0) {
    grid.hidden = true;
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  grid.hidden = false;
  const fragment = document.createDocumentFragment();
  savedEntries.forEach((entry) => fragment.append(makeStoryCard(entry)));
  grid.append(fragment);
}

function showFeedError() {
  const storyGrid = $("#story-grid");
  const emptyState = $("#empty-state");
  const feedError = $("#feed-error");
  const loadMore = $("#load-more");
  const resetButton = $("#reset-filters");
  storyGrid.hidden = true;
  storyGrid.setAttribute("aria-busy", "false");
  emptyState.hidden = true;
  loadMore.hidden = true;
  resetButton.hidden = true;
  feedError.hidden = false;
  setFeedStatusText("Juttujen lataus epäonnistui.");
  const list = $("#latest-list");
  if (list) {
    list.replaceChildren(
      el("li", { class: "latest-placeholder", text: "Tuoreimmat eivät ole juuri nyt saatavilla." })
    );
  }
  const updated = $("#last-updated");
  const total = $("#total-count");
  if (updated) updated.textContent = "–";
  if (total) total.textContent = "";
}

function showIndexLoadingState() {
  const storyGrid = $("#story-grid");
  const emptyState = $("#empty-state");
  const feedError = $("#feed-error");
  const loadMore = $("#load-more");
  emptyState.hidden = true;
  feedError.hidden = true;
  loadMore.hidden = true;
  storyGrid.hidden = false;
  storyGrid.innerHTML = initialSkeletonMarkup;
  storyGrid.setAttribute("aria-busy", "true");
  setFeedStatusText("Ladataan juttuja…");
}

async function retryIndex() {
  showIndexLoadingState();
  const ok = await loadIndex();
  if (ok) {
    renderLatest();
    renderChips();
    updateSavedCount();
  }
  if (state.route?.name === "home") {
    if (ok) {
      renderFeed();
    } else {
      showFeedError();
    }
  } else if (state.route?.name === "saved") {
    renderSaved();
  }
}

/* --------------------------------------------------------------------------
   Article detail
   -------------------------------------------------------------------------- */

function normalizedAnalysis(data) {
  const analysis = data && typeof data.analysis === "object" && data.analysis ? data.analysis : {};
  const opinion =
    analysis.opinion && typeof analysis.opinion === "object" ? analysis.opinion : {};
  const factCheck =
    analysis.fact_check && typeof analysis.fact_check === "object"
      ? analysis.fact_check
      : {};
  return {
    opinion: {
      label: asText(opinion.label).toUpperCase(),
      explanation: asText(opinion.explanation),
    },
    wikipedia: Array.isArray(analysis.wikipedia) ? analysis.wikipedia : [],
    factCheck: {
      claims: Array.isArray(factCheck.claims) ? factCheck.claims : [],
      queries: Array.isArray(factCheck.queries) ? factCheck.queries : [],
      results: Array.isArray(factCheck.results) ? factCheck.results : [],
      comparison: asText(factCheck.comparison),
    },
  };
}

function normalizedSources(data) {
  if (!Array.isArray(data.sources)) return [];
  return data.sources.filter((source) => source && typeof source === "object");
}

function renderOriginals(data, sources) {
  const list = $("#originals-list");
  const count = $("#originals-count");
  list.replaceChildren();
  if (count) count.textContent = String(sources.length);
  if (sources.length === 0) {
    list.append(
      el("p", {
        class: "info-empty",
        text: "Alkuperäisiä lähteitä ei ole merkitty tähän juttuun.",
      })
    );
    return;
  }

  sources.forEach((source, index) => {
    const outlet = asText(source.source, "Tuntematon");
    const originalTitle = asText(source.original_title || source.title, data.title);
    const url = safeExternalUrl(source.url);
    const stamp = formatSourceStamp(source);
    const summary = el(
      "summary",
      { class: "source-summary" },
      el("span", { class: "source-index", text: String(index + 1).padStart(2, "0") }),
      el(
        "span",
        { class: "source-summary-main" },
        el("span", { class: "source-outlet", text: `Lähde ${index + 1} · ${outlet}` }),
        el("span", { class: "source-title", text: originalTitle }),
        stamp ? el("span", { class: "source-meta", text: stamp }) : null
      ),
      el("span", { class: "source-chevron" }, icon("chevron"))
    );
    const body = el("div", { class: "source-body" });
    const text = asText(source.text);
    if (text) {
      body.append(el("p", { class: "source-text", text }));
    } else {
      body.append(
        el("p", {
          class: "source-body-note",
          text: "Tämän jutun koko tekstiä ei ole tallennettu sivustolle. Voit lukea sen alkuperäisestä lähteestä.",
        })
      );
    }
    if (url) {
      body.append(
        el(
          "a",
          {
            class: "source-link",
            href: url,
            target: "_blank",
            rel: "noopener noreferrer",
          },
          "Avaa alkuperäinen juttu",
          icon("external", { size: 14 })
        )
      );
    } else {
      body.append(
        el("p", {
          class: "source-body-note",
          text: "Alkuperäisen jutun linkkiä ei ole saatavilla.",
        })
      );
    }
    list.append(el("details", { class: "source-item" }, summary, body));
  });
}

function makeResultLink(result) {
  const url = safeExternalUrl(result.url);
  if (!url) return null;
  const title = asText(result.title, "Ei otsikkoa");
  const snippet = asText(result.snippet);
  return el(
    "li",
    {},
    el(
      "a",
      {
        class: "result-link",
        href: url,
        target: "_blank",
        rel: "noopener noreferrer",
      },
      el("span", { class: "result-title", text: title }),
      el("span", { class: "result-domain", text: `${externalHost(url)} ↗` }),
      snippet ? el("span", { class: "result-snippet", text: snippet }) : null
    )
  );
}

function renderFactCheck(analysis) {
  const box = $("#fact-check-content");
  box.replaceChildren();
  const fact = analysis.factCheck;
  const claims = fact.claims.map((claim) => asText(claim)).filter(Boolean).slice(0, 5);
  const queries = fact.queries.map((query) => asText(query)).filter(Boolean).slice(0, 8);
  const results = fact.results
    .filter((result) => result && typeof result === "object" && safeExternalUrl(result.url))
    .slice(0, 5);
  const comparison = fact.comparison;

  if (claims.length === 0) {
    box.append(
      el("p", {
        class: "info-empty",
        text:
          comparison ||
          "Faktantarkistusta ei voitu tehdä tälle jutulle (ei selkeitä väittämiä).",
      })
    );
    return;
  }

  box.append(
    el(
      "div",
      { class: "claims-card" },
      el("p", { class: "fact-card-label", text: "AI:n poimimat väittämät" }),
      el(
        "ol",
        { class: "claim-list" },
        claims.map((claim) => el("li", { text: claim }))
      )
    )
  );

  const details = el("details", { class: "fact-details" });
  details.append(
    el(
      "summary",
      {},
      `Hakulauseet ja löydetyt lähteet · ${queries.length} hakua, ${pluralLahde(results.length)}`
    )
  );
  const detailsBody = el("div", { class: "fact-details-body" });
  const queriesBlock = el(
    "div",
    { class: "fact-subsection" },
    el("h3", { text: "Käytetyt hakulauseet" }),
    queries.length
      ? el(
          "ul",
          { class: "query-list" },
          queries.map((query) => el("li", { text: query }))
        )
      : el("p", { class: "info-empty", text: "Hakulauseita ei muodostettu." })
  );
  detailsBody.append(queriesBlock);

  const resultItems = results.map(makeResultLink).filter(Boolean);
  detailsBody.append(
    el(
      "div",
      { class: "fact-subsection" },
      el("h3", { text: "Löydetyt verkkolähteet" }),
      resultItems.length
        ? el("ul", { class: "result-list" }, resultItems)
        : el("p", {
            class: "info-empty",
            text: "Vaihtoehtoisia verkkolähteitä ei löytynyt.",
          })
    )
  );
  details.append(detailsBody);
  box.append(details);

  if (comparison) {
    box.append(
      el(
        "div",
        { class: "comparison-card" },
        el("p", { class: "fact-card-label", text: "Vertailu muihin lähteisiin" }),
        el("p", { class: "comparison-text", text: comparison })
      )
    );
  }
}

function renderTone(analysis) {
  const box = $("#tone-content");
  box.replaceChildren();
  const opinion = analysis.opinion;
  const allowed = ["UUTINEN", "ANALYYSI", "MIELIPIDE"];
  const label = allowed.includes(opinion.label) ? opinion.label : "";
  const explanation = opinion.explanation || (label ? "Perustelua ei saatu." : "Sävyarviota ei voitu tehdä tälle jutulle.");
  const card = el("div", {
    class: `tone-card${label ? ` tone-card--${label.toLowerCase()}` : ""}`,
  });
  card.append(
    el(
      "div",
      { class: "tone-head" },
      el("span", { class: "tone-badge", text: label || "EI ARVIOTA" }),
      el("span", { class: "tone-caption", text: "AI:n sävyarvio" })
    ),
    el("p", { class: "tone-explanation", text: explanation }),
    el("p", {
      class: "tone-note",
      text: "Luokittelu on suuntaa antava. Uutinen voi sisältää tulkintaa ja mielipide faktapohjaista tietoa.",
    })
  );
  box.append(card);
}

function renderWikipedia(analysis) {
  const box = $("#wikipedia-content");
  box.replaceChildren();
  const seen = new Set();
  const links = [];
  for (const item of analysis.wikipedia) {
    if (!item || typeof item !== "object") continue;
    const url = safeExternalUrl(item.url);
    const title = asText(item.title);
    if (!url || !title || seen.has(url)) continue;
    seen.add(url);
    links.push({ url, title });
    if (links.length >= 8) break;
  }
  if (links.length === 0) {
    box.append(
      el("p", {
        class: "info-empty",
        text: "Wikipedia-artikkeleita ei löytynyt tälle aiheelle.",
      })
    );
    return;
  }
  box.append(
    el(
      "div",
      { class: "wiki-links" },
      links.map((link) =>
        el(
          "a",
          {
            class: "wiki-card",
            href: link.url,
            target: "_blank",
            rel: "noopener noreferrer",
          },
          el("span", { class: "wiki-mark", "aria-hidden": "true", text: "W" }),
          el(
            "span",
            { class: "wiki-text" },
            el("span", { class: "wiki-title", text: link.title, title: link.title }),
            el("span", { class: "wiki-domain", text: `${externalHost(link.url)} ↗` })
          )
        )
      )
    )
  );
}

function fillArticle(data) {
  const sources = normalizedSources(data);
  const analysis = normalizedAnalysis(data);
  const sourceCount = sources.length || Math.max(1, Number(data.source_count) || 1);
  const category = asText(data.category, "Juttu");
  const summary = asText(data.summary, "Tiivistelmää ei ole saatavilla.");
  const date = formatPublicationDate(data);
  const updated = formatUpdated(data.created_at);

  $("#article-category").textContent = category;
  $("#article-crumb-category").textContent = category;
  const articleDate = $("#article-date");
  articleDate.textContent = date || "Ajankohta ei tiedossa";
  const dateTime = publicationDatetime(data);
  if (dateTime) articleDate.setAttribute("datetime", dateTime);
  else articleDate.removeAttribute("datetime");
  $("#article-reading-time").textContent = readingTimeLabel(summary);
  $("#article-title").textContent = asText(data.title, "Nimetön juttu");
  $("#article-summary").textContent = summary;
  $("#article-source-count").textContent =
    sourceCount === 1 ? "1 alkuperäinen juttu" : `${sourceCount} alkuperäistä juttua`;
  $("#article-updated").textContent = updated || "äskettäin";

  const saveButton = $("#save-article");
  const id = ARTICLE_ID_PATTERN.test(asText(data.id)) ? asText(data.id) : state.route?.id || "";
  saveButton.dataset.bookmark = id;
  saveButton.dataset.title = asText(data.title, "Juttu");
  updateBookmarkButton(saveButton);

  renderOriginals(data, sources);
  renderFactCheck(analysis);
  renderTone(analysis);
  renderWikipedia(analysis);

  const firstUrl = sources.map((source) => safeExternalUrl(source.url)).find(Boolean) || "";
  const asideLink = $("#aside-primary-source");
  if (firstUrl) {
    asideLink.href = firstUrl;
    asideLink.hidden = false;
  } else {
    asideLink.removeAttribute("href");
    asideLink.hidden = true;
  }
}

function showArticleNotFound(version) {
  if (version !== state.routeVersion) return;
  showView("notfound");
  setActiveNav("notfound");
  setMeta("Sivua ei löytynyt – Nahkanews", "Haettua sivua ei löytynyt Nahkanews-arkistosta.");
  scrollInstantly(0);
  focusRouteTarget();
}

async function loadArticle(id, version) {
  const loading = $("#article-loading");
  const error = $("#article-error");
  const shell = $("#article-shell");
  loading.hidden = false;
  error.hidden = true;
  shell.hidden = true;
  setMeta("Ladataan juttua – Nahkanews", DEFAULT_DESCRIPTION);

  let data = state.detailCache.get(id);
  if (!data) {
    try {
      const response = await fetch(
        new URL(`data/articles/${encodeURIComponent(id)}.json`, SITE_BASE),
        { cache: "no-cache" }
      );
      if (response.status === 404) {
        showArticleNotFound(version);
        return;
      }
      if (!response.ok) throw new Error(`Jutun lataus epäonnistui (HTTP ${response.status}).`);
      data = await response.json();
      if (!data || typeof data !== "object" || !asText(data.title)) {
        throw new Error("Jutun muoto oli odottamaton.");
      }
      state.detailCache.set(id, data);
    } catch (loadError) {
      if (version !== state.routeVersion) return;
      loading.hidden = true;
      error.hidden = false;
      setMeta("Juttua ei saatu ladattua – Nahkanews", DEFAULT_DESCRIPTION);
      focusRouteTarget();
      return;
    }
  }
  if (version !== state.routeVersion) return;

  fillArticle(data);
  loading.hidden = true;
  error.hidden = true;
  shell.hidden = false;
  setMeta(`${asText(data.title)} – Nahkanews`, asText(data.summary).slice(0, 160));
  focusRouteTarget("#article-title");
}

/* --------------------------------------------------------------------------
   Blog
   -------------------------------------------------------------------------- */

const BLOG_DESCRIPTION =
  "Nahkanewsin blogi: pidempiä ajatuksia uutisista, mediasta ja kaikesta siltä väliltä.";

function normalizedBlogPosts(payload) {
  if (!payload || !Array.isArray(payload.posts)) return [];
  const posts = [];
  for (const raw of payload.posts) {
    if (!raw || typeof raw !== "object") continue;
    const slug = asText(raw.slug);
    const title = asText(raw.title);
    const html = asText(raw.html);
    const date = asText(raw.date);
    if (!BLOG_SLUG_PATTERN.test(slug) || !title || !html || !date) continue;
    posts.push({
      slug,
      title,
      date,
      excerpt: asText(raw.excerpt),
      html,
      reading_time_minutes: Math.max(
        1,
        Math.round(Number(raw.reading_time_minutes) || 1)
      ),
    });
  }
  posts.sort(
    (a, b) => b.date.localeCompare(a.date) || b.slug.localeCompare(a.slug)
  );
  return posts;
}

async function fetchBlog() {
  if (state.blog) return state.blog;
  if (!state.blogPromise) {
    state.blogPromise = (async () => {
      const response = await fetch(new URL("data/blog.json", SITE_BASE), {
        cache: "no-cache",
      });
      if (!response.ok) {
        throw new Error(`Blogin lataus epäonnistui (HTTP ${response.status}).`);
      }
      const payload = await response.json();
      if (!payload || !Array.isArray(payload.posts)) {
        throw new Error("Blogin muoto oli odottamaton.");
      }
      return payload;
    })();
  }
  try {
    const payload = await state.blogPromise;
    state.blog = payload;
    state.blogError = null;
    return payload;
  } catch (error) {
    state.blogError = error;
    return null;
  } finally {
    state.blogPromise = null;
  }
}

function makeBlogEntry(post) {
  const href = `/blogi/${encodeURIComponent(post.slug)}`;
  return el(
    "article",
    { class: "blog-entry" },
    el("time", {
      class: "blog-entry-date",
      datetime: post.date,
      text: formatDate(post.date) || post.date,
    }),
    el(
      "div",
      { class: "blog-entry-main" },
      el("span", { class: "blog-entry-kicker", text: "Blogi" }),
      el(
        "h2",
        { class: "blog-entry-title" },
        el("a", { class: "blog-entry-link", href, text: post.title })
      ),
      post.excerpt
        ? el("p", { class: "blog-entry-excerpt", text: post.excerpt })
        : null,
      el(
        "div",
        { class: "blog-entry-footer" },
        el("span", {
          text: `${post.reading_time_minutes} min luku`,
        }),
        el("span", {
          class: "blog-entry-arrow",
          "aria-hidden": "true",
          text: "→",
        })
      )
    )
  );
}

function renderBlogIndex(payload) {
  const loading = $("#blog-loading");
  const error = $("#blog-error");
  const empty = $("#blog-empty");
  const list = $("#blog-list");
  const posts = normalizedBlogPosts(payload);
  loading.hidden = true;
  error.hidden = true;
  if (posts.length === 0) {
    empty.hidden = false;
    list.hidden = true;
    list.replaceChildren();
  } else {
    empty.hidden = true;
    list.hidden = false;
    list.replaceChildren(...posts.map(makeBlogEntry));
  }
  setMeta("Blogi – Nahkanews", BLOG_DESCRIPTION);
  focusRouteTarget("#blog-title");
}

async function loadBlogIndex(version) {
  const loading = $("#blog-loading");
  const error = $("#blog-error");
  const empty = $("#blog-empty");
  const list = $("#blog-list");
  loading.hidden = false;
  error.hidden = true;
  empty.hidden = true;
  list.hidden = true;
  setMeta("Blogi – Nahkanews", BLOG_DESCRIPTION);

  const payload = state.blog || (await fetchBlog());
  if (version !== state.routeVersion) return;
  if (!payload) {
    loading.hidden = true;
    error.hidden = false;
    setMeta("Blogia ei saatu ladattua – Nahkanews", BLOG_DESCRIPTION);
    focusRouteTarget();
    return;
  }
  renderBlogIndex(payload);
}

function showBlogPostNotFound(version) {
  if (version !== state.routeVersion) return;
  showView("notfound");
  setActiveNav("notfound");
  setMeta("Sivua ei löytynyt – Nahkanews", "Haettua blogikirjoitusta ei löytynyt.");
  scrollInstantly(0);
  focusRouteTarget();
}

function fillBlogPost(post) {
  $("#blog-post-crumb").textContent = post.title;
  $("#blog-post-title").textContent = post.title;
  const dateNode = $("#blog-post-date");
  dateNode.textContent = formatDate(post.date) || post.date;
  dateNode.setAttribute("datetime", post.date);
  $("#blog-post-reading").textContent = `${post.reading_time_minutes} min luku`;
  // Generated by pipeline/blog.py, which escapes text and only emits safe links.
  $("#blog-post-body").innerHTML = post.html;
}

async function loadBlogPost(slug, version) {
  const loading = $("#blog-post-loading");
  const error = $("#blog-post-error");
  const shell = $("#blog-post-shell");
  loading.hidden = false;
  error.hidden = true;
  shell.hidden = true;
  setMeta("Ladataan kirjoitusta – Nahkanews", BLOG_DESCRIPTION);

  const payload = state.blog || (await fetchBlog());
  if (version !== state.routeVersion) return;
  if (!payload) {
    loading.hidden = true;
    error.hidden = false;
    setMeta("Blogia ei saatu ladattua – Nahkanews", BLOG_DESCRIPTION);
    focusRouteTarget();
    return;
  }
  const post = normalizedBlogPosts(payload).find((item) => item.slug === slug);
  if (!post) {
    showBlogPostNotFound(version);
    return;
  }
  fillBlogPost(post);
  loading.hidden = true;
  error.hidden = true;
  shell.hidden = false;
  setMeta(`${post.title} – Blogi – Nahkanews`, post.excerpt || BLOG_DESCRIPTION);
  focusRouteTarget("#blog-post-title");
}

/* --------------------------------------------------------------------------
   Päivän visailu
   -------------------------------------------------------------------------- */

const QUIZ_DESCRIPTION =
  "Testaa, kuinka hyvin tiedät päivän uutiset. Nahkanewsin kymmenen monivalintakysymyksen visailu.";

function normalizedQuiz(payload) {
  if (!payload || typeof payload !== "object" || !Array.isArray(payload.questions)) return null;
  if (payload.questions.length === 0) return null;
  if (typeof payload.intro !== "string" || !payload.intro.trim()) return null;
  const questions = [];
  for (const raw of payload.questions) {
    if (!raw || typeof raw !== "object") return null;
    if (typeof raw.question !== "string" || !raw.question.trim()) return null;
    if (typeof raw.article_id !== "string" || !ARTICLE_ID_PATTERN.test(raw.article_id)) return null;
    if (!Array.isArray(raw.options) || raw.options.length < 2) return null;
    if (!raw.options.every((option) => typeof option === "string" && option.trim())) return null;
    if (
      !Number.isInteger(raw.answer_index) ||
      raw.answer_index < 0 ||
      raw.answer_index >= raw.options.length
    ) {
      return null;
    }
    if (typeof raw.explanation !== "string" || !raw.explanation.trim()) return null;
    questions.push({
      article_id: raw.article_id,
      article_title: typeof raw.article_title === "string" ? raw.article_title : "",
      category: typeof raw.category === "string" ? raw.category : "",
      question: raw.question.trim(),
      options: raw.options.map((option) => option.trim()),
      answer_index: raw.answer_index,
      explanation: raw.explanation.trim(),
    });
  }
  return {
    date: typeof payload.date === "string" ? payload.date : "",
    intro: payload.intro.trim(),
    questions,
  };
}

async function fetchQuiz() {
  if (state.quiz) return state.quiz;
  if (!state.quizPromise) {
    state.quizPromise = (async () => {
      const response = await fetch(new URL("data/quiz.json", SITE_BASE), { cache: "no-cache" });
      if (response.status === 404) return null;
      if (!response.ok) {
        throw new Error(`Visailun lataus epäonnistui (HTTP ${response.status}).`);
      }
      const payload = await response.json();
      const quiz = normalizedQuiz(payload);
      if (!quiz) throw new Error("Visailun muoto oli odottamaton.");
      return quiz;
    })();
  }
  try {
    const quiz = await state.quizPromise;
    state.quiz = quiz;
    state.quizError = null;
    return quiz;
  } catch (error) {
    state.quizError = error;
    return undefined;
  } finally {
    state.quizPromise = null;
  }
}

function showQuizPanel(panelId) {
  for (const id of ["quiz-loading", "quiz-empty", "quiz-error", "quiz-game", "quiz-result"]) {
    const node = document.getElementById(id);
    if (node) node.hidden = id !== panelId;
  }
}

function setQuizHeader(quiz) {
  const title = $("#quiz-title");
  const intro = $("#quiz-intro");
  const meta = $("#quiz-meta");
  if (title) title.textContent = "Testaa päivän uutiset.";
  if (!quiz) {
    if (intro) intro.textContent = "";
    if (meta) meta.textContent = "";
    return;
  }
  if (intro) intro.textContent = quiz.intro;
  if (meta) {
    const dateText = formatDate(quiz.date) || quiz.date;
    meta.textContent = [dateText, `${quiz.questions.length} kysymystä`, "AI:n koostama"].filter(Boolean).join(" · ");
  }
}

function resetQuizRun() {
  if (!state.quiz) return;
  state.quizRun = {
    date: state.quiz.date,
    index: 0,
    answers: Array(state.quiz.questions.length).fill(null),
    finished: false,
  };
}

function quizResultCount() {
  if (!state.quiz || !state.quizRun) return 0;
  return state.quizRun.answers.reduce(
    (total, answer, index) =>
      total + (answer === state.quiz.questions[index].answer_index ? 1 : 0),
    0
  );
}

function renderQuizQuestion() {
  if (!state.quiz || !state.quizRun) return;
  const quiz = state.quiz;
  const run = state.quizRun;
  const question = quiz.questions[run.index];
  const selected = run.answers[run.index];
  const answered = selected !== null;
  const answeredCount = run.answers.filter((answer) => answer !== null).length;
  showQuizPanel("quiz-game");

  const category = question.category ? ` · ${question.category}` : "";
  $("#quiz-progress-label").textContent = `Kysymys ${run.index + 1} / ${quiz.questions.length}${category}`;
  $("#quiz-score-preview").textContent = answeredCount > 0 ? `Oikein: ${quizResultCount()}` : "";
  const progress = $("#quiz-progress");
  progress.setAttribute("aria-valuemax", String(quiz.questions.length));
  progress.setAttribute("aria-valuenow", String(run.index + 1));
  $("#quiz-progress-fill").style.width = `${((run.index + 1) / quiz.questions.length) * 100}%`;
  $("#quiz-question").textContent = question.question;

  const optionButtons = question.options.map((option, index) => {
    const label = el("label", { class: "quiz-option" });
    const input = el("input", {
      type: "radio",
      name: "quiz-option",
      value: String(index),
    });
    input.checked = selected === index;
    input.disabled = answered;
    input.required = !answered;
    label.append(input, el("span", { class: "quiz-option-text", text: option }));
    if (answered) {
      let marker = "";
      if (index === question.answer_index) {
        label.classList.add("quiz-option--correct");
        marker = "Oikea vastaus";
      } else if (index === selected) {
        label.classList.add("quiz-option--wrong");
        marker = "Valintasi";
      }
      if (marker) label.append(el("span", { class: "quiz-option-marker", text: marker }));
    }
    return label;
  });
  $("#quiz-options").replaceChildren(...optionButtons);

  const feedback = $("#quiz-feedback");
  const submit = $("#quiz-submit");
  const next = $("#quiz-next");
  if (answered) {
    const correct = selected === question.answer_index;
    feedback.hidden = false;
    feedback.className = `quiz-feedback ${correct ? "quiz-feedback--correct" : "quiz-feedback--wrong"}`;
    const heading = el("strong", { text: correct ? "Oikein!" : "Väärin." });
    const text = correct
      ? question.explanation
      : `Oikea vastaus: ${question.options[question.answer_index]}. ${question.explanation}`;
    feedback.replaceChildren(
      heading,
      el("p", { text }),
      el("a", {
        class: "quiz-feedback-link",
        href: articleHref(question.article_id),
        text: `Lue juttu: ${question.article_title || "avaa artikkeli"} →`,
      })
    );
    submit.hidden = true;
    next.hidden = false;
    next.textContent = run.index === quiz.questions.length - 1 ? "Näytä tulos" : "Seuraava kysymys";
  } else {
    feedback.hidden = true;
    feedback.replaceChildren();
    submit.hidden = false;
    next.hidden = true;
  }
}

function submitQuizAnswer() {
  if (!state.quiz || !state.quizRun) return;
  const chosen = $("#quiz-options input[name='quiz-option']:checked");
  if (!chosen) return;
  state.quizRun.answers[state.quizRun.index] = Number(chosen.value);
  renderQuizQuestion();
  const feedback = $("#quiz-feedback");
  if (feedback) {
    feedback.tabIndex = -1;
    feedback.focus({ preventScroll: true });
  }
}

function nextQuizQuestion() {
  if (!state.quiz || !state.quizRun) return;
  const run = state.quizRun;
  if (run.index >= state.quiz.questions.length - 1) {
    run.finished = true;
    renderQuizResult();
    return;
  }
  run.index += 1;
  renderQuizQuestion();
  const question = $("#quiz-question");
  if (question) {
    question.scrollIntoView({
      behavior: prefersReducedMotion() ? "auto" : "smooth",
      block: "center",
    });
    question.focus({ preventScroll: true });
  }
}

function renderQuizResult() {
  if (!state.quiz || !state.quizRun) return;
  const quiz = state.quiz;
  const run = state.quizRun;
  const score = quizResultCount();
  const total = quiz.questions.length;
  showQuizPanel("quiz-result");
  const title =
    score === total
      ? "Täydet pisteet!"
      : score >= Math.ceil(total * 0.7)
        ? "Vahva suoritus!"
        : score >= Math.ceil(total * 0.4)
          ? "Ihan hyvä."
          : "Uutiset vaativat vielä lukemista.";
  $("#quiz-result-title").textContent = title;
  $("#quiz-result-lead").textContent = `Sait ${score} / ${total} oikein. Avaa kysymys alta, niin näet oikean vastauksen ja perustelun.`;

  const review = quiz.questions.map((question, index) => {
    const answer = run.answers[index];
    const correct = answer === question.answer_index;
    const summary = el(
      "summary",
      {},
      el("span", {
        class: `quiz-review-state ${correct ? "quiz-review-state--correct" : "quiz-review-state--wrong"}`,
        text: correct ? "Oikein" : "Väärin",
      }),
      el("span", { text: question.question })
    );
    const body = el(
      "div",
      { class: "quiz-review-body" },
      el("p", {
        text: `Vastauksesi: ${answer === null ? "–" : question.options[answer]}`,
      }),
      el("p", { text: `Oikea vastaus: ${question.options[question.answer_index]}` }),
      el("p", { text: question.explanation }),
      el("a", {
        href: articleHref(question.article_id),
        text: `Lue juttu: ${question.article_title || "avaa artikkeli"} →`,
      })
    );
    return el("details", { class: "quiz-review-item" }, summary, body);
  });
  $("#quiz-review").replaceChildren(...review);
  const heading = $("#quiz-result-title");
  if (heading) heading.focus({ preventScroll: true });
}

function restartQuiz() {
  if (!state.quiz) return;
  resetQuizRun();
  renderQuizQuestion();
  const question = $("#quiz-question");
  if (question) {
    question.focus({ preventScroll: true });
    question.scrollIntoView({
      behavior: prefersReducedMotion() ? "auto" : "smooth",
      block: "center",
    });
  }
}

async function loadQuiz(version) {
  setMeta("Päivän visailu – Nahkanews", QUIZ_DESCRIPTION);
  showQuizPanel("quiz-loading");
  const quiz = state.quiz || (await fetchQuiz());
  if (version !== state.routeVersion) return;
  if (quiz === undefined) {
    setQuizHeader(null);
    showQuizPanel("quiz-error");
    setMeta("Visailua ei saatu ladattua – Nahkanews", QUIZ_DESCRIPTION);
    focusRouteTarget("#quiz-title");
    return;
  }
  if (quiz === null) {
    setQuizHeader(null);
    showQuizPanel("quiz-empty");
    setMeta("Päivän visailu – Nahkanews", QUIZ_DESCRIPTION);
    focusRouteTarget("#quiz-title");
    return;
  }
  setQuizHeader(quiz);
  if (!state.quizRun || state.quizRun.date !== quiz.date) resetQuizRun();
  if (state.quizRun.finished) {
    renderQuizResult();
  } else {
    renderQuizQuestion();
  }
  focusRouteTarget("#quiz-title");
}

/* --------------------------------------------------------------------------
   Routing
   -------------------------------------------------------------------------- */

function parseRoute() {
  const raw = window.location.pathname.replace(/^\/+|\/+$/g, "");
  const parts = raw
    ? raw
        .split("/")
        .filter(Boolean)
        .map((part) => {
          try {
            return decodeURIComponent(part);
          } catch (error) {
            return "";
          }
        })
    : [];
  if (parts.length === 0) return { name: "home" };
  if (parts[0] === "juttu" && parts.length === 2 && ARTICLE_ID_PATTERN.test(parts[1])) {
    return { name: "article", id: parts[1] };
  }
  if (parts[0] === "blogi" && parts.length === 1) return { name: "blog" };
  if (
    parts[0] === "blogi" &&
    parts.length === 2 &&
    BLOG_SLUG_PATTERN.test(parts[1])
  ) {
    return { name: "blogPost", slug: parts[1] };
  }
  if (parts[0] === "tallennetut" && parts.length === 1) return { name: "saved" };
  if (parts[0] === "tietoa" && parts.length === 1) return { name: "about" };
  if (parts[0] === "visailu" && parts.length === 1) return { name: "quiz" };
  return { name: "notfound" };
}

function redirectLegacyHashRoute() {
  if (!window.location.hash.startsWith("#/")) return false;
  try {
    const legacy = new URL(window.location.hash.slice(1), window.location.origin);
    window.history.replaceState(null, "", `${legacy.pathname}${legacy.search}`);
    return true;
  } catch (error) {
    return false;
  }
}

function showView(name) {
  for (const view of $$(".view")) {
    view.hidden = view.dataset.view !== name;
  }
}

function setActiveNav(name) {
  let active = name;
  if (name === "article") active = "home";
  if (name === "blogPost") active = "blog";
  for (const link of $$("[data-nav]")) {
    if (link.dataset.nav === active) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}

function takeScrollFeedFlag() {
  try {
    const value = sessionStorage.getItem(SCROLL_FEED_KEY) === "1";
    if (value) sessionStorage.removeItem(SCROLL_FEED_KEY);
    return value;
  } catch (error) {
    return false;
  }
}

async function route() {
  const previous = state.route;
  const next = parseRoute();
  const version = ++state.routeVersion;
  if (previous?.name === "home" && next.name !== "home") {
    state.homeScrollY = window.scrollY;
  }
  state.route = next;
  state.focusOnRoute = previous !== null;
  showView(next.name);
  setActiveNav(next.name);

  if (next.name === "home") {
    const scrollToFeed = takeScrollFeedFlag();
    setMeta(DEFAULT_TITLE, DEFAULT_DESCRIPTION);
    if (state.index) {
      const feedError = $("#feed-error");
      if (feedError) feedError.hidden = true;
      renderFeed();
    } else if (state.indexError) {
      showFeedError();
    }
    if (scrollToFeed) {
      requestAnimationFrame(() => {
        $("#feed")?.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      });
    } else if (
      previous &&
      ["article", "blog", "blogPost"].includes(previous.name) &&
      typeof state.homeScrollY === "number" &&
      state.homeScrollY >= 0
    ) {
      const restoreY = state.homeScrollY;
      requestAnimationFrame(() => scrollInstantly(restoreY));
    } else {
      scrollInstantly(0);
    }
    focusRouteTarget();
    return;
  }

  if (next.name === "article") {
    scrollInstantly(0);
    await loadArticle(next.id, version);
    return;
  }

  if (next.name === "blog") {
    scrollInstantly(0);
    await loadBlogIndex(version);
    return;
  }

  if (next.name === "blogPost") {
    scrollInstantly(0);
    await loadBlogPost(next.slug, version);
    return;
  }

  if (next.name === "saved") {
    setMeta("Tallennetut jutut – Nahkanews", "Nahkanewsin tallennetut jutut tässä selaimessa.");
    renderSaved();
    scrollInstantly(0);
    focusRouteTarget();
    return;
  }

  if (next.name === "quiz") {
    scrollInstantly(0);
    await loadQuiz(version);
    return;
  }

  if (next.name === "about") {
    setMeta("Miten tämä syntyy – Nahkanews", "Näin Nahkanews kokoaa uutiset, arvioi sävyn ja tarkistaa väitteitä. Kevyt ja rauhallinen uutiskooste.");
    scrollInstantly(0);
    focusRouteTarget();
    return;
  }

  setMeta("Sivua ei löytynyt – Nahkanews", "Haettua sivua ei löytynyt Nahkanews-arkistosta.");
  scrollInstantly(0);
  focusRouteTarget();
}

/* --------------------------------------------------------------------------
   Search and filter events
   -------------------------------------------------------------------------- */

function applySearch(value) {
  state.filters.query = value;
  state.filters.limit = PAGE_SIZE;
  const clear = $("#search-clear");
  if (clear) clear.hidden = value.trim() === "";
  renderFeed();
  scrollFeedIfNeeded();
}

function resetFilters() {
  state.filters.query = "";
  state.filters.category = "all";
  state.filters.limit = PAGE_SIZE;
  const input = $("#search-input");
  if (input) input.value = "";
  const clear = $("#search-clear");
  if (clear) clear.hidden = true;
  const sort = $("#sort-select");
  if (sort) sort.value = state.filters.sort;
  renderChips();
  renderFeed();
}

function bindStaticEvents() {
  $("#theme-toggle")?.addEventListener("click", toggleTheme);

  const searchForm = $("#search-form");
  const searchInput = $("#search-input");
  const searchClear = $("#search-clear");
  searchForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    window.clearTimeout(state.searchTimer);
    applySearch(searchInput?.value || "");
  });
  searchInput?.addEventListener("input", () => {
    window.clearTimeout(state.searchTimer);
    state.searchTimer = window.setTimeout(() => applySearch(searchInput.value), 150);
  });
  searchInput?.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && searchInput.value) {
      event.preventDefault();
      window.clearTimeout(state.searchTimer);
      searchInput.value = "";
      applySearch("");
    }
  });
  searchClear?.addEventListener("click", () => {
    if (searchInput) {
      searchInput.value = "";
      searchInput.focus();
    }
    applySearch("");
  });

  $("#sort-select")?.addEventListener("change", (event) => {
    state.filters.sort = event.currentTarget.value;
    state.filters.limit = PAGE_SIZE;
    renderFeed();
    scrollFeedIfNeeded();
  });
  $("#reset-filters")?.addEventListener("click", resetFilters);
  $("#empty-clear")?.addEventListener("click", () => {
    resetFilters();
    const feed = $("#feed");
    if (feed) feed.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
  });
  $("#load-more")?.addEventListener("click", () => {
    state.filters.limit += PAGE_SIZE;
    renderFeed();
  });
  $("#retry-load")?.addEventListener("click", retryIndex);
  $("#article-retry")?.addEventListener("click", () => {
    if (state.route?.name !== "article") return;
    state.focusOnRoute = true;
    loadArticle(state.route.id, ++state.routeVersion);
  });
  $("#quiz-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    submitQuizAnswer();
  });
  $("#quiz-next")?.addEventListener("click", nextQuizQuestion);
  $("#quiz-restart")?.addEventListener("click", restartQuiz);
  $("#quiz-retry")?.addEventListener("click", () => {
    state.quiz = null;
    state.quizError = null;
    state.quizPromise = null;
    state.quizRun = null;
    route().catch(handleFatal);
  });
  $("#save-article")?.addEventListener("click", () => {
    const id = $("#save-article")?.dataset.bookmark || "";
    if (id) toggleSaved(id);
  });

  document.addEventListener("click", (event) => {
    const blogRetry = event.target.closest("[data-blog-retry]");
    if (blogRetry) {
      event.preventDefault();
      state.blog = null;
      state.blogError = null;
      route().catch(handleFatal);
      return;
    }
    const copyButton = event.target.closest("[data-copy-link]");
    if (copyButton) {
      event.preventDefault();
      copyCurrentLink();
      return;
    }
    const tocButton = event.target.closest("[data-scroll-target]");
    if (tocButton) {
      const target = document.getElementById(tocButton.dataset.scrollTarget || "");
      if (target) {
        target.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "start",
        });
      }
      return;
    }
    const feedLink = event.target.closest("[data-scroll-feed]");
    if (feedLink) {
      if (state.route?.name === "home") {
        event.preventDefault();
        $("#feed")?.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "start",
        });
      } else {
        try {
          sessionStorage.setItem(SCROLL_FEED_KEY, "1");
        } catch (error) {
          /* The link still navigates home. */
        }
      }
    }
  });

  document.addEventListener("click", (event) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    const anchor = event.target.closest("a[href]");
    if (!anchor || (anchor.target && anchor.target !== "_self") || anchor.hasAttribute("download")) {
      return;
    }
    const url = new URL(anchor.href, window.location.href);
    if (url.origin !== window.location.origin || url.hash) return;
    const current = new URL(window.location.href);
    if (url.pathname === current.pathname && url.search === current.search) {
      event.preventDefault();
      return;
    }
    event.preventDefault();
    window.history.pushState(null, "", `${url.pathname}${url.search}`);
    route().catch(handleFatal);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    const tag = target && target.tagName ? target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
    if (state.route?.name !== "home") return;
    event.preventDefault();
    const input = $("#search-input");
    if (input) {
      $("#feed")?.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      input.focus({ preventScroll: true });
    }
  });

  window.addEventListener("popstate", () => {
    route().catch(handleFatal);
  });
  window.addEventListener("hashchange", () => {
    if (redirectLegacyHashRoute()) route().catch(handleFatal);
  });
}

function handleFatal(error) {
  console.error("Nahkanews: odottamaton virhe", error);
  showToast("Jotain meni pieleen. Lataa sivu uudelleen.");
}

async function init() {
  const storyGrid = $("#story-grid");
  initialSkeletonMarkup = storyGrid ? storyGrid.innerHTML : "";
  state.saved = readSaved();
  updateSavedCount();
  syncThemeUi();
  const year = $("#year");
  if (year) year.textContent = String(new Date().getFullYear());
  bindStaticEvents();

  const ok = await loadIndex();
  if (ok) {
    renderLatest();
    renderChips();
    updateSavedCount();
  } else {
    renderLatest();
  }
  redirectLegacyHashRoute();
  await route();
}

init().catch(handleFatal);
