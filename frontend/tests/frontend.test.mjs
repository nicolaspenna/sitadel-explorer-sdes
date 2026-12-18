import assert from "node:assert/strict";
import test from "node:test";

import {
  buildQuickCompanyUrls,
  escapeHtml,
  extractSiren,
  formatDateFr,
  formatIntFr,
  formatSiren,
  formatSiret,
} from "../js/formatters.js";
import { computeNextSort } from "../js/resultsTable.js";
import {
  ALL_DATASETS,
  hydrateStateFromUrl,
  serializeApiQuery,
  store,
} from "../js/state.js";

test("formatters: escapeHtml, formatIntFr, SIREN/SIRET, dates et URLs", () => {
  assert.equal(escapeHtml('<script>"test"&</script>'), "&lt;script&gt;&quot;test&quot;&amp;&lt;/script&gt;");
  assert.equal(formatIntFr(null), "—");
  assert.equal(formatIntFr(undefined), "—");
  assert.equal(formatIntFr(1234), "1\u202f234");
  assert.equal(formatSiren("842123456"), "842 123 456");
  assert.equal(formatSiret("84212345600017"), "842 123 456 00017");
  assert.equal(formatDateFr("2026-09-16"), "16/09/2026");
  assert.equal(formatDateFr(null), "—");

  assert.equal(extractSiren({ applicant_siren: " 540 090 867 " }), "540090867");
  assert.equal(extractSiren({ applicant_siret: "84212345600017" }), "842123456");
  assert.equal(extractSiren({ applicant_siren: "123" }), "");

  const urls = buildQuickCompanyUrls("SCI NINA", "540090867", "PARIS");
  assert.ok(urls.googleUrl.includes("google.com/search?q="));
  assert.ok(urls.linkedinUrl.includes("linkedin.com/search/results/companies/"));
});

test("state: hydrateStateFromUrl valide strictement les paramètres et bloque les injections", () => {
  hydrateStateFromUrl(
    "?datasets=logements,locaux&q=%20540090867%20&q_mode=bogus&years=2025,1999,2024&months=3,13&etats=2,6&adv=[1,2,3]&loc_labels=[%7B%22kind%22:%22departement%22,%22code%22:%2275%22,%22label%22:%22Paris%20(75)%22%7D,%7B%22kind%22:%22bad%22,%22code%22:%22x%22%7D]&sort_by=-permit_id&page=999999&page_size=77&view=rows&group=unknown"
  );

  assert.deepEqual(store.filters.datasets, ["logements", "locaux"]);
  assert.equal(store.filters.q, "540090867");
  assert.equal(store.filters.qMode, "auto");
  assert.deepEqual(store.filters.years, [2024, 2025]);
  assert.deepEqual(store.filters.months, ["03"]);
  assert.deepEqual(store.filters.etats, [2, 6]);
  assert.deepEqual(store.filters.adv, {});
  assert.deepEqual(store.filters.locations, [
    { kind: "departement", code: "75", label: "Paris (75)" },
  ]);
  assert.equal(store.filters.sortBy, "-permit_id");
  assert.equal(store.filters.page, 5000);
  assert.equal(store.filters.pageSize, 20);
  assert.equal(store.viewMode, "rows");
  assert.equal(store.groupBy, "none");
});

test("state: datasets=all et round-trip serializeApiQuery", () => {
  hydrateStateFromUrl(
    '?datasets=all&adv={"SURF_LOC_CREEE":{"op":"range","min":"100","max":"500"}}&sort_by=-commune&page=2&page_size=50'
  );
  assert.deepEqual(store.filters.datasets, ALL_DATASETS);
  assert.deepEqual(store.filters.adv, {
    SURF_LOC_CREEE: { op: "range", min: "100", max: "500" },
  });
  const qs = serializeApiQuery(store.filters);
  assert.ok(qs.includes("datasets=all"));
  assert.ok(qs.includes("sort_by=-commune"));
  assert.ok(qs.includes("page=2"));
  assert.ok(qs.includes("page_size=50"));
});

test("resultsTable: computeNextSort privilégie croissant pour texte/dossier et décroissant pour dates/surfaces", () => {
  assert.equal(computeNextSort("permit_id", "-auth_date"), "permit_id");
  assert.equal(computeNextSort("permit_id", "permit_id"), "-permit_id");
  assert.equal(computeNextSort("etat", "-etat"), "etat");
  assert.equal(computeNextSort("commune", "commune"), "-commune");
  assert.equal(computeNextSort("auth_date", "permit_id"), "-auth_date");
  assert.equal(computeNextSort("auth_date", "-auth_date"), "auth_date");
  assert.equal(computeNextSort("surface", "-auth_date"), "-surface");
});
