"use strict";

document.querySelector(".binary").textContent = "01010111 01100101 01100010 01000010 01101111 01111000 ".repeat(150);

async function showDownload() {
  const localHosts = ["127.0.0.1", "localhost", "[::1]", "download.bradytachy.com"];
  const origin = localHosts.includes(location.hostname)
    ? location.origin
    : "https://download.bradytachy.com";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(origin + "/status", {
      credentials: "omit", cache: "no-store", signal: controller.signal
    });
    if (!response.ok) return;
    const file = await response.json();
    if (!file.available || typeof file.name !== "string" ||
        !/^[a-f0-9]{64}$/.test(file.version) || !Number.isFinite(file.size)) return;

    document.getElementById("filename").textContent = file.name;
    const unit = ["B", "KB", "MB", "GB", "TB", "PB"];
    const scale = Math.min(unit.length - 1, Math.floor(Math.log10(Math.max(1, file.size)) / 3));
    const size = (file.size / 1000 ** scale).toLocaleString(undefined, { maximumFractionDigits: 2 });
    const meta = document.getElementById("filemeta");
    meta.textContent = size + " " + unit[scale] + " · " +
      file.files.toLocaleString() + (file.files === 1 ? " file" : " files");
    meta.hidden = false;
    const link = document.getElementById("download");
    link.href = origin + "/download/" + file.version;
    link.removeAttribute("aria-disabled");
  } catch {
    // The public page also works while the Mac is asleep or unconfigured.
  } finally {
    clearTimeout(timer);
  }
}

showDownload();
