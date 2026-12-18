/**
 * Hydratation asynchrone par lots (max 20 SIREN/appel) des dirigeants RNE / INPI en vue liste.
 */

import { fetchCompaniesBatch } from "./api.js";
import { extractSiren } from "./formatters.js";
import { store } from "./state.js";

const BATCH_SIZE = 20;
let govBatchAbort = null;

export function cancelCompanyHydration() {
  if (govBatchAbort) {
    govBatchAbort.abort();
    govBatchAbort = null;
  }
}

export async function hydratePageCompanies(items, onHydrated) {
  if (!items || !items.length) return;

  const missingSirens = [];
  const seen = new Set();
  for (const item of items) {
    const clean = extractSiren(item);
    if (clean && !(clean in store.companiesBySiren) && !seen.has(clean)) {
      seen.add(clean);
      missingSirens.push(clean);
    }
  }

  if (!missingSirens.length) {
    onHydrated(false);
    return;
  }

  cancelCompanyHydration();
  const controller = new AbortController();
  govBatchAbort = controller;

  let hadNonAbortError = false;
  for (let i = 0; i < missingSirens.length; i += BATCH_SIZE) {
    if (controller.signal.aborted) return;
    const chunk = missingSirens.slice(i, i + BATCH_SIZE);
    try {
      const payload = await fetchCompaniesBatch(chunk, controller.signal);
      const map = payload?.companies || {};
      for (const s of chunk) {
        store.companiesBySiren[s] = map[s] ?? { found: false, siren: s };
      }
      onHydrated(false);
    } catch (err) {
      if (err.name === "AbortError") return;
      hadNonAbortError = true;
    }
  }

  if (hadNonAbortError && !controller.signal.aborted) {
    onHydrated(true);
  }
}
