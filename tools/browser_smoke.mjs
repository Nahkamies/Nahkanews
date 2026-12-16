/**
 * Optional local browser smoke test. Requires Chrome/Chromium and Node 22+.
 *
 * Usage:
 *   python -m http.server 8765 --directory site
 *   node tools/browser_smoke.mjs
 *
 * It drives headless Chrome over the DevTools protocol without any npm
 * dependencies. Screenshots and results are written to ./shots/.
 */
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SHOTS = path.join(ROOT, "shots");
const BASE_URL = process.env.SITE_URL || "http://127.0.0.1:8765/";
const CHROME =
  process.env.CHROME_PATH ||
  (process.platform === "win32"
    ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
    : "/usr/bin/google-chrome");
const PORT = 9300 + Math.floor(Math.random() * 500);
const PROFILE = path.join(SHOTS, `chrome-smoke-${Date.now()}`);

fs.mkdirSync(SHOTS, { recursive: true });
fs.mkdirSync(PROFILE, { recursive: true });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const results = [];

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

async function step(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name}`);
  } catch (error) {
    results.push({ name, ok: false, error: error.message });
    console.log(`FAIL ${name}: ${error.message}`);
  }
}

const chrome = spawn(
  CHROME,
  [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-crash-reporter",
    "--disable-breakpad",
    "--disable-features=Crashpad",
    "--no-first-run",
    "--hide-scrollbars",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${PROFILE}`,
    "--window-size=1440,1000",
    "about:blank",
  ],
  { stdio: "ignore" }
);

let ws;
let nextId = 1;
const pending = new Map();
const exceptions = [];
const consoleErrors = [];

function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expression) {
  const response = await send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (response.exceptionDetails) {
    throw new Error(
      response.exceptionDetails.exception?.description ||
        response.exceptionDetails.text ||
        "Runtime.evaluate failed"
    );
  }
  return response.result.value;
}

async function waitFor(expression, timeout = 10000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    try {
      if (await evaluate(expression)) return true;
    } catch (error) {
      /* Page may be navigating. */
    }
    await sleep(80);
  }
  throw new Error(`Timeout waiting for: ${expression}`);
}

async function viewport(width, height, colorScheme = "light", mobile = false) {
  await send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: mobile ? 2 : 1,
    mobile,
  });
  await send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-color-scheme", value: colorScheme }],
  });
}

async function navigate(url) {
  await send("Page.navigate", { url });
  await waitFor("document.readyState === 'complete'", 15000);
  await sleep(350);
}

async function reload() {
  await send("Page.reload", { ignoreCache: true });
  await waitFor("document.readyState === 'complete'", 15000);
  await sleep(450);
}

async function screenshot(name, { fullPage = false } = {}) {
  const params = { format: "png", fromSurface: true };
  if (fullPage) {
    const metrics = await send("Page.getLayoutMetrics");
    const size = metrics.cssContentSize || metrics.contentSize;
    params.captureBeyondViewport = true;
    params.clip = { x: 0, y: 0, width: size.width, height: size.height, scale: 1 };
  }
  const response = await send("Page.captureScreenshot", params);
  fs.writeFileSync(path.join(SHOTS, name), Buffer.from(response.data, "base64"));
}

async function scrollToSelector(selector) {
  await evaluate(
    `document.querySelector(${JSON.stringify(selector)})?.scrollIntoView({block: "start"})`
  );
  await sleep(200);
}

async function resetFilters() {
  await evaluate(`
    (() => {
      const input = document.querySelector('#search-input');
      if (input && input.value) {
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
      }
      const reset = document.querySelector('#reset-filters');
      if (reset && !reset.hidden) reset.click();
    })()
  `);
  await sleep(300);
}

async function overflowReport() {
  return evaluate(`
    (() => {
      const width = window.innerWidth;
      const bad = [...document.querySelectorAll('body *')].filter((node) => {
        const style = getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden' || style.position === 'fixed') return false;
        const rect = node.getBoundingClientRect();
        return rect.width > 0 && (rect.right > width + 1 || rect.left < -1);
      }).slice(0, 12).map((node) => ({
        tag: node.tagName.toLowerCase(),
        id: node.id || '',
        class: typeof node.className === 'string' ? node.className : '',
        right: Math.round(node.getBoundingClientRect().right),
      }));
      return { width, scrollWidth: document.documentElement.scrollWidth, offenders: bad };
    })()
  `);
}

try {
  let targets;
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      targets = await response.json();
      if (targets.length) break;
    } catch (error) {
      /* Chrome is still starting. */
    }
    await sleep(150);
  }
  if (!targets || !targets.length) throw new Error("Chrome DevTools endpoint did not start.");
  const target = targets.find((item) => item.type === "page") || targets[0];
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  ws.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const handler = pending.get(message.id);
      if (!handler) return;
      pending.delete(message.id);
      if (message.error) handler.reject(new Error(message.error.message));
      else handler.resolve(message.result || {});
      return;
    }
    if (message.method === "Runtime.exceptionThrown") {
      exceptions.push(
        message.params.exceptionDetails?.exception?.description ||
          message.params.exceptionDetails?.text ||
          "Uncaught exception"
      );
    }
    if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
      consoleErrors.push(
        message.params.args.map((arg) => arg.value || arg.description || "").join(" ")
      );
    }
  });

  await send("Page.enable");
  await send("Runtime.enable");
  try {
    await send("Browser.grantPermissions", {
      origin: new URL(BASE_URL).origin,
      permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"],
    });
  } catch (error) {
    console.log(`Clipboard permission grant skipped: ${error.message}`);
  }

  await viewport(1440, 1000, "light", false);
  await navigate(BASE_URL);
  await waitFor("document.querySelectorAll('#story-grid .story-card').length === 9");

  await step("Etusivu lataa ensimmäiset 9 juttua ja leadin", async () => {
    const state = await evaluate(`({
      title: document.title,
      cards: document.querySelectorAll('#story-grid .story-card').length,
      leads: document.querySelectorAll('#story-grid .story-card--lead').length,
      latest: document.querySelectorAll('#latest-list .latest-item').length,
      chips: [...document.querySelectorAll('.chip')].map((b) => b.textContent.trim()),
      category: document.querySelector('.story-card--lead .story-category')?.textContent,
      total: document.querySelector('#total-count').textContent,
      more: document.querySelector('#load-more').textContent,
      latestMeta: document.querySelector('#latest-list .latest-meta').textContent,
      cardTime: document.querySelector('#story-grid .story-card .story-footer time')?.textContent || '',
      heroMentionsRss: /rss/i.test(document.querySelector('.hero-lead').textContent),
      overflow: document.documentElement.scrollWidth <= window.innerWidth + 1
    })`);
    assert(state.cards === 9, `kortteja ${state.cards}, odotettiin 9`);
    assert(state.leads === 1, "lead-kortteja pitää olla yksi");
    assert(state.latest === 3, "tuoreimpia pitää olla kolme");
    assert(state.category.includes("Kotimaa"), "leadin kategorian pitää olla Kotimaa");
    assert(state.total === "12 juttua", `kokonaismäärä oli ${state.total}`);
    assert(state.more.includes("(3)"), `lisää-painikkeen teksti oli ${state.more}`);
    assert(/klo \d{2}\.\d{2}/.test(state.latestMeta), `tuoreimpien kellonaika puuttuu: ${state.latestMeta}`);
    assert(/klo \d{2}\.\d{2}/.test(state.cardTime), `juttukortin kellonaika puuttuu: ${state.cardTime}`);
    assert(!state.heroMentionsRss, "etusivun esittely mainitsee yhä RSS-syötteet");
    assert(state.overflow, "työpöytänäkymässä on vaakavieritys");
  });
  await screenshot("home-light-desktop-top.png");
  await screenshot("home-light-desktop-full.png", { fullPage: true });

  await step("Näytä lisää -painike lataa loput jutut", async () => {
    await evaluate("document.querySelector('#load-more').click()");
    await sleep(250);
    const result = await evaluate(`({
      cards: document.querySelectorAll('#story-grid .story-card').length,
      hidden: document.querySelector('#load-more').hidden,
      leads: document.querySelectorAll('#story-grid .story-card--lead').length
    })`);
    assert(result.cards === 12, `jatkon jälkeen kortteja ${result.cards}`);
    assert(result.hidden, "lisää-painike jäi näkyviin, vaikka jutut loppuivat");
    assert(result.leads === 1, "lead-kortti katoaa tai monistuu jatkon jälkeen");
  });

  await step("Hakutulos suodattaa ja tyhjennys palauttaa listan", async () => {
    await evaluate(`(() => {
      const input = document.querySelector('#search-input');
      input.value = 'poliisi';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await sleep(320);
    const result = await evaluate(`({
      cards: document.querySelectorAll('#story-grid .story-card').length,
      lead: document.querySelectorAll('#story-grid .story-card--lead').length,
      count: document.querySelector('#result-count').textContent,
      clearHidden: document.querySelector('#search-clear').hidden,
      every: [...document.querySelectorAll('.story-card')].every((card) => card.textContent.toLowerCase().includes('poliisi'))
    })`);
    assert(result.cards >= 3, `poliisi-hakuja odotettiin vähintään 3, saatiin ${result.cards}`);
    assert(result.lead === 0, "suodatetussa näkymässä ei pidä olla lead-korttia");
    assert(result.count.includes("hakutulos"), `status oli ${result.count}`);
    assert(!result.clearHidden, "tyhjennyspainikkeen pitäisi näkyä");
    assert(result.every, "hakutulos sisältää jutun ilman hakusanaa");
    await evaluate("document.querySelector('#search-clear').click()");
    await sleep(300);
    const restored = await evaluate(`({
      cards: document.querySelectorAll('#story-grid .story-card').length,
      value: document.querySelector('#search-input').value,
      lead: document.querySelectorAll('#story-grid .story-card--lead').length
    })`);
    assert(restored.cards === 9 && restored.value === "" && restored.lead === 1, "haun tyhjennys ei palauttanut näkymää");
  });

  await step("Aiheryhmäsuodatin ja järjestys toimivat", async () => {
    await evaluate(`(() => {
      const chip = [...document.querySelectorAll('.chip')].find((b) => b.textContent.includes('Keski-Suomi'));
      chip.click();
    })()`);
    await sleep(250);
    const filtered = await evaluate(`({
      cards: document.querySelectorAll('#story-grid .story-card').length,
      pressed: [...document.querySelectorAll('.chip')].filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent.trim()),
      categories: [...document.querySelectorAll('#story-grid .story-category')].map((n) => n.textContent.trim())
    })`);
    assert(filtered.cards === 4, `Keski-Suomi-kortteja ${filtered.cards}, odotettiin 4`);
    assert(filtered.pressed.length === 1 && filtered.pressed[0].includes("Keski-Suomi"), "aktiivinen chip väärin");
    assert(filtered.categories.every((c) => c === "Keski-Suomi"), "väärän kategorian kortteja suodatuksessa");
    await resetFilters();

    await evaluate(`(() => {
      const select = document.querySelector('#sort-select');
      select.value = 'oldest';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await sleep(200);
    const firstTitle = await evaluate("document.querySelector('#story-grid .story-title')?.textContent");
    assert(firstTitle.startsWith("Poliisi kiristi ylinopeusvalvontaa"), `vanhin juttu oli ${firstTitle}`);
    await evaluate(`(() => {
      const select = document.querySelector('#sort-select');
      select.value = 'newest';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await sleep(200);
  });

  await step("Näppäin / siirtää fokuksen hakuun", async () => {
    await evaluate(`document.activeElement?.blur(); document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true }))`);
    await sleep(150);
    const active = await evaluate("document.activeElement?.id");
    assert(active === "search-input", `fokus oli ${active}`);
    await evaluate("document.activeElement.blur()");
  });

  await step("Teemapainike vaihtaa teeman ja tallentaa valinnan", async () => {
    await evaluate("document.querySelector('#theme-toggle').click()");
    await sleep(200);
    const dark = await evaluate(`({
      theme: document.documentElement.dataset.theme,
      stored: localStorage.getItem('nahkanews:theme'),
      label: document.querySelector('#theme-toggle').getAttribute('aria-label')
    })`);
    assert(dark.theme === "dark", "teema ei vaihtunut tummaksi");
    assert(dark.stored === "dark", "teemaa ei tallennettu");
    assert(dark.label.includes("vaaleaan"), "teemanapin saavutettavuusnimi ei päivittynyt");
    await evaluate("document.querySelector('#toast').classList.remove('is-visible')");
    await screenshot("home-dark-desktop-top.png");
    await evaluate("document.querySelector('#theme-toggle').click()");
    await sleep(250);
    await evaluate("document.querySelector('#toast').classList.remove('is-visible')");
  });

  await step("Juttusivu avautuu ja näyttää tiivistelmän, lähteet ja analyysit", async () => {
    await evaluate("document.querySelector('.story-card--lead .story-link').click()");
    await waitFor("location.pathname.startsWith('/juttu/') && !document.querySelector('#article-shell').hidden", 10000);
    await sleep(400);
    const data = await evaluate(`({
      path: location.pathname,
      title: document.querySelector('#article-title').textContent,
      summary: document.querySelector('#article-summary').textContent,
      sources: document.querySelectorAll('#originals-list .source-item').length,
      claims: document.querySelectorAll('.claim-list li').length,
      tone: document.querySelector('.tone-badge')?.textContent,
      wiki: document.querySelectorAll('.wiki-card').length,
      sourceLink: document.querySelector('.source-link')?.href,
      externalRel: document.querySelector('.source-link')?.rel,
      articleDate: document.querySelector('#article-date').textContent,
      articleDateAttr: document.querySelector('#article-date').getAttribute('datetime') || '',
      docTitle: document.title
    })`);
    assert(data.title.startsWith("Helsingin poliisi vastasi"), `väärä juttu: ${data.title}`);
    assert(data.summary.includes("81 000"), "tiivistelmä puuttuu");
    assert(data.sources === 1, "lähdekortteja pitää olla yksi");
    assert(data.claims === 3, "väittämiä pitää olla kolme");
    assert(data.tone === "ANALYYSI", `sävyarvio oli ${data.tone}`);
    assert(data.wiki === 1, "Wikipedia-kortteja pitää olla yksi");
    assert(data.sourceLink.startsWith("https://high.fi/"), "lähdelinkki puuttuu");
    assert(data.externalRel.includes("noopener"), "ulkoisesta linkistä puuttuu noopener");
    assert(/klo \d{2}\.\d{2}/.test(data.articleDate), `julkaisun kellonaika puuttuu: ${data.articleDate}`);
    assert(data.articleDateAttr.includes("T"), "julkaisuajan datetime-attribuutti puuttuu");
    assert(data.docTitle.includes("Helsingin poliisi"), "dokumentin otsikko ei päivittynyt");
  });
  await screenshot("article-light-desktop-top.png");

  await step("Lähdekortti avautuu ja kertoo puuttuvasta alkuperäistekstistä", async () => {
    const before = await evaluate("document.querySelector('.source-item').open");
    assert(before === false, "lähdekortin pitäisi olla aluksi suljettu");
    await evaluate("document.querySelector('.source-item summary').click()");
    await sleep(150);
    const after = await evaluate(`({
      open: document.querySelector('.source-item').open,
      note: document.querySelector('.source-item .source-body-note')?.textContent || '',
      bodyVisible: getComputedStyle(document.querySelector('.source-item .source-body')).display !== 'none'
    })`);
    assert(after.open === true && after.bodyVisible, "lähdekortti ei avautunut");
    assert(after.note.includes("ei ole tallennettu"), "puuttuvan tekstin huomautus puuttuu");
    await scrollToSelector("#fact-check");
    await screenshot("article-light-desktop-factcheck.png");
  });

  await step("Faktatarkistuksen tiedot avautuvat ja Wikipedialinkki on turvallinen", async () => {
    await evaluate("document.querySelector('.fact-details summary').click()");
    await sleep(150);
    const fact = await evaluate(`({
      open: document.querySelector('.fact-details').open,
      queries: document.querySelectorAll('.query-list li').length,
      resultsEmpty: document.querySelector('.fact-details .info-empty')?.textContent || '',
      comparison: document.querySelector('.comparison-text')?.textContent || '',
      wikiHref: document.querySelector('.wiki-card')?.href || '',
      wikiRel: document.querySelector('.wiki-card')?.rel || ''
    })`);
    assert(fact.open, "faktatarkistuksen tiedot eivät avautuneet");
    assert(fact.queries === 2, `hakulauseita ${fact.queries}, odotettiin 2`);
    assert(fact.resultsEmpty.includes("ei löytynyt"), "tyhjän lähdetuloksen viesti puuttuu");
    assert(fact.comparison.includes("Vertailua ei voitu"), "vertailuteksti puuttuu");
    assert(fact.wikiHref.startsWith("https://fi.wikipedia.org/"), "Wikipedia-linkki väärä");
    assert(fact.wikiRel.includes("noopener"), "Wikipedia-linkistä puuttuu noopener");
    await scrollToSelector("#wikipedia");
    await screenshot("article-light-desktop-bottom.png");
  });

  await step("Tallennus toimii ja tallennetut jutut -näkymä päivittyy", async () => {
    await evaluate("window.scrollTo(0, 0); document.querySelector('#save-article').click()");
    await sleep(200);
    const saved = await evaluate(`({
      pressed: document.querySelector('#save-article').getAttribute('aria-pressed'),
      label: document.querySelector('#save-article [data-bookmark-label]').textContent,
      count: document.querySelector('[data-saved-count]').textContent,
      stored: JSON.parse(localStorage.getItem('nahkanews:saved:v1') || '[]')
    })`);
    assert(saved.pressed === "true" && saved.label === "Tallennettu", "juttu ei tallentunut");
    assert(saved.count === "1" && saved.stored.length === 1, "tallennusmäärä tai localStorage väärin");

    await evaluate("history.pushState(null, '', '/tallennetut'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-saved').hidden && document.querySelectorAll('#saved-grid .story-card').length === 1");
    await sleep(400);
    await evaluate("document.querySelector('#toast').classList.remove('is-visible')");
    await sleep(250);
    const savedView = await evaluate(`({
      title: document.title,
      cards: document.querySelectorAll('#saved-grid .story-card').length,
      activeNav: [...document.querySelectorAll('[data-nav][aria-current="page"]')].map((n) => n.dataset.nav)
    })`);
    assert(savedView.cards === 1, "tallennettuja kortteja ei näy");
    assert(savedView.activeNav.length >= 1 && savedView.activeNav.every((n) => n === "saved"), "navigaatio ei korostu");
    await screenshot("saved-light-desktop.png");

    await evaluate("document.querySelector('#saved-grid .bookmark-btn').click()");
    await sleep(200);
    const empty = await evaluate(`({
      cards: document.querySelectorAll('#saved-grid .story-card').length,
      emptyVisible: !document.querySelector('#saved-empty').hidden,
      count: JSON.parse(localStorage.getItem('nahkanews:saved:v1') || '[]').length
    })`);
    assert(empty.cards === 0 && empty.emptyVisible && empty.count === 0, "poisto tallennuksista ei päivittänyt näkymää");
  });

  await step("Linkin kopiointi antaa palautteen", async () => {
    await evaluate("history.pushState(null, '', '/'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-home').hidden");
    await evaluate("document.querySelector('#story-card')?.scrollIntoView(); document.querySelector('#story-grid .story-card--lead .story-link').click()");
    await waitFor("!document.querySelector('#article-shell').hidden");
    await sleep(400);
    const point = await evaluate(`(() => {
      const button = document.querySelector('[data-copy-link]');
      button.scrollIntoView({ block: 'center' });
      const rect = button.getBoundingClientRect();
      return { x: Math.round(rect.x + rect.width / 2), y: Math.round(rect.y + rect.height / 2) };
    })()`);
    await sleep(120);
    await send("Input.dispatchMouseEvent", {
      type: "mousePressed",
      x: point.x,
      y: point.y,
      button: "left",
      clickCount: 1,
    });
    await send("Input.dispatchMouseEvent", {
      type: "mouseReleased",
      x: point.x,
      y: point.y,
      button: "left",
      clickCount: 1,
    });
    await sleep(350);
    const toast = await evaluate(`(async () => ({
      visible: document.querySelector('#toast').classList.contains('is-visible'),
      text: document.querySelector('#toast').textContent,
      clipboard: await navigator.clipboard.readText().catch((error) => 'VIRHE: ' + error.message)
    }))()`);
    assert(toast.visible && toast.text.includes("Linkki"), `kopiointipalaute puuttui: ${toast.text}`);
    assert(toast.clipboard.includes("/juttu/") && !toast.clipboard.includes("#/"), `leikepöydällä oli ${toast.clipboard}`);
  });

  await step("Tietoa-sivu ja tuntematon reitti toimivat", async () => {
    await evaluate("history.pushState(null, '', '/tietoa'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-about').hidden");
    await sleep(400);
    await evaluate("document.querySelector('#toast').classList.remove('is-visible')");
    await sleep(250);
    const about = await evaluate(`({
      title: document.title,
      steps: document.querySelectorAll('.how-step').length,
      faq: document.querySelectorAll('.faq-list details').length,
      text: document.querySelector('#view-about').textContent,
      overflow: document.documentElement.scrollWidth <= window.innerWidth + 1
    })`);
    assert(about.steps === 3 && about.faq === 5, "tietoa-sivun sisältö puuttuu");
    assert(about.title.includes("Miten tämä syntyy"), "tietoa-sivun otsikko puuttuu");
    assert(!/github|rss/i.test(about.text), "tietoa-sivulla on yhä GitHub- tai RSS-maininta");
    assert(!/julkaisu githubissa/i.test(about.text), "julkaisu GitHubissa -osuus on yhä sivulla");
    assert(about.overflow, "tietoa-sivulla on vaakavieritys");
    await screenshot("about-light-desktop-full.png", { fullPage: true });
    await evaluate("history.pushState(null, '', '/sivua-ei-ole'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-notfound').hidden");
    assert((await evaluate("document.querySelector('#view-notfound h1').textContent")).includes("ei löytynyt"), "404-näkymä puuttuu");
  });

  await step("Blogi-sivu ja blogikirjoituksen reitti toimivat", async () => {
    const blogResponse = await fetch(new URL("data/blog.json", BASE_URL), { cache: "no-store" });
    assert(blogResponse.ok, `blog.json-palvelin vastasi ${blogResponse.status}`);
    const blog = await blogResponse.json();
    await evaluate("history.pushState(null, '', '/blogi'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-blog').hidden");
    const activeNav = await evaluate(`[...document.querySelectorAll('[data-nav][aria-current="page"]')].map((node) => node.dataset.nav)`);
    assert(activeNav.length >= 1 && activeNav.every((name) => name === "blog"), `blogin navigaatio väärin: ${activeNav.join(',')}`);
    if (!Array.isArray(blog.posts) || blog.posts.length === 0) {
      await waitFor("!document.querySelector('#blog-empty').hidden && document.querySelector('#blog-loading').hidden");
      await sleep(350);
      const empty = await evaluate(`({
        title: document.title,
        heading: document.querySelector('#blog-title').textContent,
        text: document.querySelector('#blog-empty').textContent,
        errorHidden: document.querySelector('#blog-error').hidden,
        overflow: document.documentElement.scrollWidth <= window.innerWidth + 1
      })`);
      assert(empty.heading === "Blogi", "blogin otsikko puuttuu");
      assert(empty.title.includes("Blogi"), "blogin dokumentin otsikko puuttuu");
      assert(empty.errorHidden && empty.text.includes("Ensimmäinen kirjoitus"), "blogin tyhjä tila puuttuu");
      assert(empty.overflow, "blogisivulla on vaakavieritys");
      await screenshot("blog-empty-desktop.png");
      await evaluate("history.pushState(null, '', '/blogi/2026-12-18-ei-ole'); dispatchEvent(new PopStateEvent('popstate'))");
      await waitFor("!document.querySelector('#view-notfound').hidden");
      assert((await evaluate("document.querySelector('#view-notfound h1').textContent")).includes("ei löytynyt"), "tuntematon blogikirjoitus ei näytä 404-näkymää");
      return;
    }
    await waitFor(`document.querySelectorAll('#blog-list .blog-entry').length === ${blog.posts.length}`);
    await sleep(350);
    const entries = await evaluate(`({
      count: document.querySelectorAll('#blog-list .blog-entry').length,
      firstTitle: document.querySelector('#blog-list .blog-entry-title').textContent,
      hasExcerpt: Boolean(document.querySelector('#blog-list .blog-entry-excerpt')?.textContent),
      listVisible: !document.querySelector('#blog-list').hidden
    })`);
    assert(entries.count === blog.posts.length && entries.listVisible, "blogin kirjoituslista puuttuu");
    assert(entries.firstTitle === blog.posts[0].title && entries.hasExcerpt, "blogin ensimmäinen kirjoitus tai tiivistelmä puuttuu");
    await screenshot("blog-list-desktop.png");
    await evaluate("document.querySelector('#blog-list .blog-entry-link').click()");
    await waitFor("!document.querySelector('#blog-post-shell').hidden");
    await sleep(400);
    const post = await evaluate(`({
      title: document.querySelector('#blog-post-title').textContent,
      body: document.querySelector('#blog-post-body').innerHTML,
      date: document.querySelector('#blog-post-date').textContent,
      reading: document.querySelector('#blog-post-reading').textContent,
      metaTitle: document.title,
      overflow: document.documentElement.scrollWidth <= window.innerWidth + 1
    })`);
    assert(post.title === blog.posts[0].title, "blogikirjoituksen otsikko väärin");
    assert(post.body.includes("<p>") && post.body === blog.posts[0].html, "blogikirjoituksen sisältö ei täsmää JSON-dataan");
    assert(/\d{4}/.test(post.date) && post.reading.includes("min"), "blogikirjoituksen päivä tai lukuaika puuttuu");
    assert(post.metaTitle.includes(blog.posts[0].title), "blogikirjoituksen dokumentin otsikko puuttuu");
    assert(post.overflow, "blogikirjoituksessa on vaakavieritys");
    await screenshot("blog-post-desktop.png");
    await evaluate("history.pushState(null, '', '/blogi'); dispatchEvent(new PopStateEvent('popstate'))");
    await waitFor("!document.querySelector('#view-blog').hidden && !document.querySelector('#blog-list').hidden");
    await waitFor("document.querySelectorAll('#blog-list .blog-entry').length > 0");
  });

  await step("Mobiilinäkymä ei vuoda sivusuunnassa ja mobiilinavigaatio näkyy", async () => {
    await viewport(390, 844, "light", true);
    await navigate(BASE_URL);
    await waitFor("document.querySelectorAll('#story-grid .story-card').length === 9");
    await sleep(400);
    const mobile = await evaluate(`({
      mobileNav: getComputedStyle(document.querySelector('.mobile-nav')).display,
      desktopNav: getComputedStyle(document.querySelector('.primary-nav')).display,
      stylesheet: Boolean(document.querySelector('link[rel="stylesheet"]')?.sheet)
    })`);
    assert(mobile.mobileNav === "flex", "mobiilinavigaatio ei näy");
    assert(mobile.desktopNav === "none", "työpöytänavigaatio näkyy mobiilissa");
    const overflow = await overflowReport();
    assert(overflow.offenders.length === 0 && overflow.scrollWidth <= overflow.width + 1, `mobiilin vaakavieritys: ${JSON.stringify(overflow)}`);
    await screenshot("home-light-mobile-top.png");
    await screenshot("home-light-mobile-full.png", { fullPage: true });
  });

  await step("Mobiilin juttusivu on luettava eikä vuoda sivusuunnassa", async () => {
    const id = await evaluate("document.querySelector('#story-grid .story-card--lead .story-link').getAttribute('href')");
    await evaluate(`history.pushState(null, '', ${JSON.stringify(id)}); dispatchEvent(new PopStateEvent('popstate'))`);
    await waitFor("!document.querySelector('#article-shell').hidden");
    await sleep(400);
    const overflow = await overflowReport();
    assert(overflow.offenders.length === 0 && overflow.scrollWidth <= overflow.width + 1, `juttusivun mobiilivuoto: ${JSON.stringify(overflow)}`);
    await screenshot("article-light-mobile-top.png");
    await evaluate("document.querySelector('.fact-details summary').click(); document.querySelector('.source-item summary').click();");
    await scrollToSelector("#fact-check");
    await screenshot("article-light-mobile-factcheck.png");
    const secondOverflow = await overflowReport();
    assert(secondOverflow.offenders.length === 0 && secondOverflow.scrollWidth <= secondOverflow.width + 1, `avattujen osioiden mobiilivuoto: ${JSON.stringify(secondOverflow)}`);
  });

  await step("Mobiilin tumma teema toimii ja tallentuu", async () => {
    await evaluate(`(() => {
      document.documentElement.style.scrollBehavior = 'auto';
      window.scrollTo(0, 0);
      document.querySelector('#theme-toggle').click();
    })()`);
    await sleep(400);
    assert((await evaluate("document.documentElement.dataset.theme")) === "dark", "mobiilin tumma teema ei kytkeytynyt");
    await evaluate("document.querySelector('#toast').classList.remove('is-visible')");
    await screenshot("article-dark-mobile-top.png");
  });

  await step("Väliresoluutiot ja 360 px pitkine yhdyssanoineen eivät vuoda", async () => {
    for (const width of [1024, 768]) {
      await viewport(width, 900, "light", false);
      await navigate(BASE_URL);
      await waitFor("document.querySelectorAll('#story-grid .story-card').length === 9");
      const overflow = await overflowReport();
      assert(
        overflow.offenders.length === 0 && overflow.scrollWidth <= overflow.width + 1,
        `${width}px etusivun vuoto: ${JSON.stringify(overflow)}`
      );
    }
    await viewport(360, 800, "light", true);
    await navigate(BASE_URL);
    await waitFor("document.querySelectorAll('#story-grid .story-card').length === 9");
    await sleep(400);
    const homeOverflow = await overflowReport();
    assert(
      homeOverflow.offenders.length === 0 && homeOverflow.scrollWidth <= homeOverflow.width + 1,
      `360px etusivun vuoto: ${JSON.stringify(homeOverflow)}`
    );
    await screenshot("home-light-mobile360-top.png");
    await navigate(
      new URL("/juttu/2026-07-13-poliisi-kiristi-ylinopeusvalvontaa-liikennevirhemaksut-lisaantyivat", BASE_URL).href
    );
    await waitFor("!document.querySelector('#article-shell').hidden");
    await sleep(400);
    const overflow = await overflowReport();
    assert(
      overflow.offenders.length === 0 && overflow.scrollWidth <= overflow.width + 1,
      `360px pitkä otsikko vuotaa: ${JSON.stringify(overflow)}`
    );
    await screenshot("article-light-mobile360-long-title.png");
  });

  await step("Selaimessa ei ollut odottamattomia virheitä", async () => {
    assert(exceptions.length === 0, `poikkeuksia: ${exceptions.join(" | ")}`);
    assert(consoleErrors.length === 0, `console-virheitä: ${consoleErrors.join(" | ")}`);
  });
} catch (error) {
  results.push({ name: "smoke test harness", ok: false, error: error.stack || String(error) });
  console.error(error);
} finally {
  try {
    if (ws && ws.readyState === WebSocket.OPEN) {
      await send("Browser.close").catch(() => {});
      ws.close();
    }
  } catch (error) {
    /* ignore cleanup errors */
  }
  await sleep(250);
  if (chrome.pid) {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/pid", String(chrome.pid), "/T", "/F"], { stdio: "ignore" });
    } else {
      try {
        chrome.kill("SIGKILL");
      } catch (error) {
        /* ignore */
      }
    }
  }
  fs.writeFileSync(
    path.join(SHOTS, "browser-smoke-report.json"),
    JSON.stringify({ results, exceptions, consoleErrors }, null, 2) + "\n"
  );
  const failed = results.filter((result) => !result.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed.`);
  process.exitCode = failed.length ? 1 : 0;
}
