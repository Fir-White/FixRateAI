const nativePrefix = "fixrate-download:";
const chunkBytes = 32 * 1024;
const downloadLimit = 32 * 1024 * 1024;
const blobPath = /^\/[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i;

function hasAndroidTransport() {
  return navigator.userAgent.includes(" FixRateAndroid/");
}

function encodeChunk(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    reader.onload = () => {
      const value = typeof reader.result === "string" ? reader.result : "";
      const base64 = value.split(";base64,")[1];
      if (base64) resolve(base64);
      else reject(new Error("Invalid file chunk"));
    };
    reader.readAsDataURL(blob);
  });
}

export function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), hasAndroidTransport() ? 30_000 : 1000);
}

export async function streamAndroidDownload(
  command: string,
  localOrigin: string,
  port: Pick<MessagePort, "postMessage" | "close">,
  read = fetch,
) {
  try {
    if (!command.startsWith(nativePrefix)) throw new Error("Unsupported download command");
    const url = new URL(command.slice(nativePrefix.length));
    const source = new URL(url.pathname);
    if (url.protocol !== "blob:" || url.origin !== localOrigin || !blobPath.test(source.pathname) || url.search || url.hash) {
      throw new Error("Invalid download source");
    }
    const response = await read(url.href);
    if (!response.ok) throw new Error("Download unavailable");
    const blob = await response.blob();
    if (!blob.size || blob.size > downloadLimit) throw new Error("Invalid download size");
    port.postMessage(`size:${blob.size}`);
    for (let offset = 0; offset < blob.size; offset += chunkBytes) {
      port.postMessage(`chunk:${await encodeChunk(blob.slice(offset, offset + chunkBytes))}`);
    }
    port.postMessage("end");
  } catch {
    port.postMessage("error");
  } finally {
    port.close();
  }
}

export function installAndroidDownloadTransport() {
  if (!hasAndroidTransport()) return;
  window.addEventListener("message", event => {
    if (window.top !== window || event.source && event.source !== window || typeof event.data !== "string"
      || !event.data.startsWith(nativePrefix) || event.ports.length !== 1) return;
    void streamAndroidDownload(event.data, window.location.origin, event.ports[0]);
  });
}
