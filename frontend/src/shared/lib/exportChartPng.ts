import { downloadBlob } from "./workspaceDownload";

export type ChartLegendItem = {
  label: string;
  color: string;
  value?: string;
};

export async function exportSvgChartToPng(
  svgEl: SVGSVGElement | null,
  options: {
    filename: string;
    title: string;
    subtitle?: string;
    legend?: ChartLegendItem[];
    siteLabel?: string;
  },
): Promise<void> {
  if (!svgEl) return;

  const clone = svgEl.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");

  const vb = svgEl.viewBox.baseVal;
  const srcW = vb && vb.width > 0 ? vb.width : svgEl.clientWidth || 1000;
  const srcH = vb && vb.height > 0 ? vb.height : svgEl.clientHeight || 260;

  // Normalize exported chart dimensions for crisp executive presentation slides
  const isSquare = srcW / srcH < 1.35;
  const chartW = isSquare ? 260 : 1080;
  const chartH = isSquare ? 260 : Math.round((srcH / srcW) * chartW);
  clone.setAttribute("width", String(chartW));
  clone.setAttribute("height", String(chartH));

  const svgText = new XMLSerializer().serializeToString(clone);
  const svgBlob = new Blob([svgText], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(svgBlob);

  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = reject;
      image.src = url;
    });

    const padX = 36;
    const padTop = 32;
    const headerH = 58;
    const legend = options.legend ?? [];
    const legendSide = isSquare && legend.length > 0;
    const canvasW = legendSide ? 820 : chartW + padX * 2;
    const legendFooterH = !legendSide && legend.length > 0 ? 40 : 0;
    const canvasH = padTop + headerH + Math.max(chartH, legendSide ? legend.length * 36 + 16 : 0) + legendFooterH + 34;

    const scale = 2;
    const canvas = document.createElement("canvas");
    canvas.width = canvasW * scale;
    canvas.height = canvasH * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.scale(scale, scale);

    // Executive dark card background
    const bgGrad = ctx.createLinearGradient(0, 0, 0, canvasH);
    bgGrad.addColorStop(0, "#122027");
    bgGrad.addColorStop(1, "#0d171c");
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, canvasW, canvasH);

    // Subtle border
    ctx.strokeStyle = "#1d3038";
    ctx.lineWidth = 1;
    ctx.strokeRect(0.5, 0.5, canvasW - 1, canvasH - 1);

    // Header: Title + Subtitle
    ctx.fillStyle = "#EAF3F2";
    ctx.font = "600 18px Manrope, system-ui, -apple-system, sans-serif";
    ctx.fillText(options.title, padX, padTop + 16);

    if (options.subtitle) {
      ctx.fillStyle = "#8DA3AC";
      ctx.font = "400 12.5px Manrope, system-ui, -apple-system, sans-serif";
      ctx.fillText(options.subtitle, padX, padTop + 37);
    }

    // Top-right stamp (date + FixRate AI)
    const today = new Date().toLocaleDateString("ru-RU");
    const stamp = options.siteLabel ? `${options.siteLabel} · ${today}` : `FixRate AI · ${today}`;
    ctx.fillStyle = "#6D848D";
    ctx.font = "500 11.5px Manrope, system-ui, -apple-system, sans-serif";
    const stampW = ctx.measureText(stamp).width;
    ctx.fillText(stamp, canvasW - padX - stampW, padTop + 15);

    // Divider
    ctx.strokeStyle = "#1a2a31";
    ctx.beginPath();
    ctx.moveTo(padX, padTop + headerH - 6);
    ctx.lineTo(canvasW - padX, padTop + headerH - 6);
    ctx.stroke();

    // Draw SVG chart
    const chartX = padX;
    const chartY = padTop + headerH + 8;
    ctx.drawImage(img, chartX, chartY, chartW, chartH);

    // Draw legend
    if (legendSide) {
      const lx = padX + chartW + 44;
      let ly = chartY + 26;
      const maxValX = canvasW - padX;
      for (const item of legend) {
        ctx.fillStyle = item.color;
        ctx.beginPath();
        ctx.arc(lx + 5, ly - 4, 4.5, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = "#EAF3F2";
        ctx.font = "500 13px Manrope, system-ui, -apple-system, sans-serif";
        ctx.fillText(item.label, lx + 18, ly);

        if (item.value) {
          ctx.fillStyle = "#9BF0E4";
          ctx.font = "600 13px Manrope, system-ui, -apple-system, sans-serif";
          const vw = ctx.measureText(item.value).width;
          ctx.fillText(item.value, maxValX - vw, ly);
        }
        ly += 34;
      }
    } else if (legend.length > 0) {
      let lx = padX;
      const ly = chartY + chartH + 26;
      for (const item of legend) {
        ctx.fillStyle = item.color;
        ctx.beginPath();
        ctx.arc(lx + 4, ly - 4, 4, 0, Math.PI * 2);
        ctx.fill();

        const text = item.value ? `${item.label}: ${item.value}` : item.label;
        ctx.fillStyle = "#A9BDC5";
        ctx.font = "500 12px Manrope, system-ui, -apple-system, sans-serif";
        ctx.fillText(text, lx + 14, ly);
        lx += ctx.measureText(text).width + 36;
      }
    }

    await new Promise<void>(resolve => {
      canvas.toBlob(blob => {
        if (blob) downloadBlob(blob, options.filename);
        resolve();
      }, "image/png");
    });
  } finally {
    URL.revokeObjectURL(url);
  }
}
