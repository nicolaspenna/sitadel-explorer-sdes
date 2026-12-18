/**
 * Utilitaires partagés de formatage, liens externes, notifications toast et presse-papiers.
 */

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function formatIntFr(n) {
  if (n === null || n === undefined || n === "") return "—";
  const num = Number(n);
  if (!Number.isFinite(num)) return "—";
  return num.toLocaleString("fr-FR");
}

export function formatSiren(s) {
  if (!s) return "";
  const d = String(s).replace(/\s+/g, "");
  return /^\d{9}$/.test(d) ? `${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6, 9)}` : d;
}

export function formatSiret(s) {
  if (!s) return "";
  const d = String(s).replace(/\s+/g, "");
  return /^\d{14}$/.test(d)
    ? `${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6, 9)} ${d.slice(9, 14)}`
    : d;
}

export function formatDateFr(iso) {
  if (!iso) return "—";
  const parts = String(iso).split("-");
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
  return String(iso);
}

export function extractSiren(item) {
  if (!item) return "";
  const raw =
    item.applicant_siren || (item.applicant_siret ? String(item.applicant_siret).slice(0, 9) : "");
  const d = String(raw || "").replace(/\s+/g, "");
  return /^\d{9}$/.test(d) ? d : "";
}

export function buildQuickCompanyUrls(name, siren, city) {
  const cleanName = (name || "").trim();
  const cleanCity = (city || "").trim();
  const cleanSiren = String(siren || "").replace(/\s+/g, "");
  const qComp = cleanName ? `"${cleanName}"${cleanCity ? ` ${cleanCity}` : ""}` : cleanSiren;
  const liKey = cleanName || cleanSiren;
  return {
    googleUrl: `https://www.google.com/search?q=${encodeURIComponent(qComp)}`,
    linkedinUrl: `https://www.linkedin.com/search/results/companies/?keywords=${encodeURIComponent(liKey)}`,
  };
}

export function showToast(message) {
  if (typeof document === "undefined") return;
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 2600);
}

export async function copyToClipboard(text, successMsg = "Copié dans le presse-papiers !") {
  if (!text) return false;
  const value = String(text);

  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      showToast(successMsg);
      return true;
    } catch {
      // Fallback execCommand ci-dessous (ex. permission refusée / onglet non focalisé)
    }
  }

  if (typeof document !== "undefined") {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    textarea.style.pointerEvents = "none";
    document.body.appendChild(textarea);
    textarea.select();
    try {
      const ok = document.execCommand("copy");
      if (ok) {
        showToast(successMsg);
        return true;
      }
    } catch {
      // Ignorer
    } finally {
      textarea.remove();
    }
  }

  showToast("Copie automatique bloquée par le navigateur.");
  return false;
}
