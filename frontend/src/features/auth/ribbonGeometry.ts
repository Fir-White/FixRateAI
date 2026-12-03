export type Point = readonly [number, number];
export type Cubic = readonly [Point, Point, Point, Point];
export type WaveFrame = { index: number; cubics: readonly Cubic[]; glow: number };
export const FLOW_WIDTH = 1200;
export const FLOW_HEIGHT = 1000;
export const CONTROL_DISPLACEMENT_LIMITS = [48, 36, 0] as const;
export type AuroraProfile = "desktop" | "mobile";
export const MOBILE_CONTROL_DISPLACEMENT_LIMITS = [72, 54, 0] as const;
const LOOP_SECONDS = 18;
const RIBBON_LAG = Math.PI / 2;
const MOBILE_RAW_GAIN = 1.6;
const MOBILE_LOWER_OFFSET = 48;
const SOURCES = [
  [[-180, 1140], [90, 1030], [480, 760], [590, 470], [870, -20], [910, -260]],
  [[220, 1260], [360, 960], [710, 720], [1000, 625], [1380, 500], [1500, 320]],
  [[-280, 340], [60, 640], [460, 540], [720, 190], [1170, -80], [1510, 160]],
];
const PHASES = [.4, 2.6, 4.9], AMPLITUDES = [12, 62, 86, 58, 78, 14];
function originalPoints(index: number): Point[] {
  return SOURCES[index].map(([x, y], point) => {
    const phase = PHASES[index] + point * .83, amplitude = AMPLITUDES[point];
    return [x + Math.sin(phase) * amplitude * .7 + Math.sin(phase * 1.7) * amplitude * .22,
      y + Math.sin(phase * 1.2) * amplitude + Math.cos(phase) * amplitude * .27];
  });
}
function cubics(points: readonly Point[]): readonly Cubic[] {
  return [[points[0], points[1], points[2], points[3]], [points[3],
    [2 * points[3][0] - points[2][0], 2 * points[3][1] - points[2][1]], points[4], points[5]]];
}
const BASE = [0, 1, 2].map(index => originalPoints(index).map(point => [Number(point[0].toFixed(2)), Number(point[1].toFixed(2))] as const));
const MOTION = [0, 1].map(index => BASE[index].map((_, point) => {
  const offset = point * .35 - index * RIBBON_LAG;
  const envelope = point === 0 || point === 5 ? 0 : Math.sin(Math.PI * point / 5) ** 2;
  return { offset, envelope, startX: Math.sin(offset), startY: Math.cos(offset) };
}));

function displacement(index: number, angle: number, gain: number): Point[] {
  return MOTION[index].map(({ offset, envelope, startX, startY }) => {
    if (envelope === 0) return [0, 0];
    const phase = angle + offset, amplitude = envelope * gain;
    return [(Math.sin(phase) - startX) * 56 * amplitude, (Math.cos(phase) - startY) * 62 * amplitude];
  });
}

/** Original composition at t=0. Each wave retains its own phases and C1 join.
 * A smooth p=8 norm includes the reflected S handle: every actual cubic control
 * stays within48/36 world px. A Bernstein/Hölder interval certificate uses the
 * GLOBAL p8 control budget to prove centerline separation>15px for ALL times,
 * above the bright-core halfwidth sum12.5, and positive x-control gaps. The
 * reflected S handle must remain in this shared budget. No frame randomness.
 * The third curve is static diffuse ambient light, without a recognizable core.
 */
export function ribbonFrame(index: number, seconds: number, profile: AuroraProfile = "desktop"): WaveFrame {
  if (index === 2) return { index, cubics: cubics(BASE[index]), glow: 1 };
  const angle = (seconds % LOOP_SECONDS) / LOOP_SECONDS * Math.PI * 2;
  const glow = .94 + .06 * Math.cos(angle - index * RIBBON_LAG);
  if (profile === "mobile") return mobileRibbonFrame(index, angle, glow);
  if (angle === 0) return { index, cubics: cubics(BASE[index]), glow };
  const raw = displacement(index, angle, 1);
  const actual = [...raw, [2 * raw[3][0] - raw[2][0], 2 * raw[3][1] - raw[2][1]] as Point];
  const limit = CONTROL_DISPLACEMENT_LIMITS[index];
  const scale = limit / Math.pow(limit ** 8 + actual.reduce((sum, point) => sum + Math.hypot(...point) ** 8, 0), 1 / 8);
  return { index, glow, cubics: cubics(BASE[index].map((point, i) => [point[0] + raw[i][0] * scale, point[1] + raw[i][1] * scale])) };
}

/** Mobile has a separate certified control hull. Moving the lower baseline
 * down48 leaves>15px all-time clearance at72/54. An additional global x budget
 * of48/36 preserves the original positive x-control gaps. Both smooth scales
 * include the reflected S handle and therefore retain the C1 join. */
function mobileRibbonFrame(index: number, angle: number, glow: number): WaveFrame {
  const raw = displacement(index, angle, MOBILE_RAW_GAIN);
  const actual = [...raw, [2 * raw[3][0] - raw[2][0], 2 * raw[3][1] - raw[2][1]] as Point];
  const limit = MOBILE_CONTROL_DISPLACEMENT_LIMITS[index];
  const scale = limit / Math.pow(limit ** 8 + actual.reduce((sum, point) => sum + Math.hypot(...point) ** 8, 0), 1 / 8);
  const xLimit = CONTROL_DISPLACEMENT_LIMITS[index];
  const xScale = xLimit / Math.pow(xLimit ** 8 + actual.reduce((sum, point) => sum + Math.abs(point[0] * scale) ** 8, 0), 1 / 8);
  return { index, glow, cubics: cubics(BASE[index].map((point, i) => [point[0] + raw[i][0] * scale * xScale, point[1] + (index === 1 ? MOBILE_LOWER_OFFSET : 0) + raw[i][1] * scale])) };
}
export function ribbonPath(frame: WaveFrame): string {
  const [first, second] = frame.cubics;
  const point = (value: Point) => `${value[0].toFixed(4)} ${value[1].toFixed(4)}`;
  return `M ${point(first[0])} C ${point(first[1])} ${point(first[2])} ${point(first[3])} S ${point(second[2])} ${point(second[3])}`;
}
export function cubicPoint(curve: Cubic, t: number): Point {
  const q = 1 - t;
  return [0, 1].map(axis => q ** 3 * curve[0][axis] + 3 * q * q * t * curve[1][axis] + 3 * q * t * t * curve[2][axis] + t ** 3 * curve[3][axis]) as unknown as Point;
}
export function flattenWave(frame: WaveFrame): readonly Point[] {
  return frame.cubics.flatMap(curve => Array.from({ length: 33 }, (_, i) => cubicPoint(curve, i / 32)));
}
