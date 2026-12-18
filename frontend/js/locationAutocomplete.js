/**
 * Autocomplétion géographique (Communes COG 2024, Codes postaux, Départements, Régions).
 */

import { suggestLocations } from "./api.js";
import { escapeHtml } from "./formatters.js";
import { store } from "./state.js";

export function initLocationAutocomplete(onLocationSelected) {
  const locInput = document.getElementById("location-input");
  const locDropdown = document.getElementById("location-dropdown");
  const locClear = document.getElementById("location-clear");
  if (!locInput || !locDropdown) return;

  let locAbort = null;
  let locDebounceTimer = null;

  locInput.addEventListener("input", () => {
    const val = locInput.value.trim();
    locClear?.classList.toggle("hidden", !val);
    clearTimeout(locDebounceTimer);
    if (val.length < 2) {
      locDropdown.classList.add("hidden");
      return;
    }

    locDebounceTimer = setTimeout(async () => {
      if (locAbort) locAbort.abort();
      locAbort = new AbortController();
      try {
        const res = await suggestLocations(val, locAbort.signal);
        if (!res.suggestions?.length) {
          locDropdown.innerHTML = `<div class="ac-item"><span class="ac-item-sub">Aucun résultat géographique pour "${escapeHtml(val)}"</span></div>`;
          locDropdown.classList.remove("hidden");
          return;
        }
        locDropdown.innerHTML = res.suggestions
          .map(
            (s, idx) => `
          <button type="button" class="ac-item" data-ac-idx="${idx}">
            <span class="ac-item-label">${escapeHtml(s.label)}</span>
            <span class="ac-item-sub">${escapeHtml(s.sublabel)}</span>
          </button>
        `
          )
          .join("");
        locDropdown.classList.remove("hidden");

        locDropdown.querySelectorAll("[data-ac-idx]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const chosen = res.suggestions[Number(btn.dataset.acIdx)];
            if (!chosen) return;
            const exists = store.filters.locations.some(
              (l) => l.kind === chosen.kind && l.code === chosen.code
            );
            if (!exists) {
              if (chosen.kind === "postal_code") {
                store.filters.locations = store.filters.locations.filter(
                  (l) => l.kind !== "postal_code"
                );
              }
              store.filters.locations.push({
                kind: chosen.kind,
                code: chosen.code,
                label: chosen.label,
              });
            }
            locInput.value = "";
            locClear?.classList.add("hidden");
            locDropdown.classList.add("hidden");
            store.filters.page = 1;
            onLocationSelected();
          });
        });
      } catch (err) {
        if (err.name !== "AbortError") {
          locDropdown.classList.add("hidden");
        }
      }
    }, 220);
  });

  locClear?.addEventListener("click", () => {
    locInput.value = "";
    locClear.classList.add("hidden");
    locDropdown.classList.add("hidden");
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest("#location-autocomplete")) {
      locDropdown.classList.add("hidden");
    }
  });
}
