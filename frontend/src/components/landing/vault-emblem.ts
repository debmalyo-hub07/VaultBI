type Vertex = readonly [number, number];
type Projected = { x: number; y: number; depth: number };

const shield: Vertex[] = [
  [-.59,-1.08],[.59,-1.08],[1.03,-.68],[1.03,.53],[.71,.88],[0,1.22],[-.71,.88],[-1.03,.53],[-1.03,-.68],
];
const glyph: Vertex[] = [[-.65,-.49],[-.38,-.49],[0,.30],[.38,-.49],[.65,-.49],[.15,.64],[-.15,.64]];

export function drawVaultEmblem(
  ctx: CanvasRenderingContext2D, width: number, height: number, yaw: number, pitch: number, floating: number,
) {
  const cx = width * .5;
  const cy = height * .425 + floating;
  const unit = Math.min(width / 4.4, height / 3.8);
  ctx.clearRect(0, 0, width, height);

  function point(x: number, y: number, z: number): Projected {
    const yy = y * Math.cos(pitch) - z * Math.sin(pitch);
    const zz = y * Math.sin(pitch) + z * Math.cos(pitch);
    const xx = x * Math.cos(yaw) + zz * Math.sin(yaw);
    const depth = -x * Math.sin(yaw) + zz * Math.cos(yaw);
    const perspective = 5.2 / (5.2 - depth);
    const angle = -.11;
    return {
      x: cx + (xx * Math.cos(angle) - yy * Math.sin(angle)) * unit * perspective,
      y: cy + (xx * Math.sin(angle) + yy * Math.cos(angle)) * unit * perspective,
      depth,
    };
  }
  function ring(outline: readonly Vertex[], scale: number, z: number) {
    return outline.map(([x, y]) => point(x * scale, y * scale, z));
  }
  function polygon(coordinates: Projected[], fill: string | CanvasGradient | null, stroke: string, width = 1) {
    ctx.beginPath();
    coordinates.forEach(({ x, y }, index) => index === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.lineWidth = width; ctx.strokeStyle = stroke; ctx.stroke(); }
  }
  function metal(stops: [number, string][]) {
    const paint = ctx.createLinearGradient(cx - unit, cy - unit, cx + unit, cy + unit);
    for (const [offset, color] of stops) paint.addColorStop(offset, color);
    return paint;
  }

  const glow = ctx.createRadialGradient(cx, cy, unit / 5, cx, cy, unit * 2.0);
  glow.addColorStop(0, "#bdc9ff55");
  glow.addColorStop(.43, "#7c85fe3f");
  glow.addColorStop(1, "#788cf400");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, width, height);

  function orbit(scale: number, rotation: number, opacity: string) {
    ctx.beginPath();
    ctx.ellipse(cx, cy, unit * 1.91 * scale, unit * .96 * scale, rotation, 0, Math.PI * 2);
    ctx.lineWidth = 1;
    ctx.strokeStyle = opacity;
    ctx.stroke();
  }
  orbit(1, -.22, "#a7bfff71");
  orbit(1.12, -.22, "#a2b4f733");
  orbit(.87, .55, "#a58ce751");
  ctx.setLineDash([2, 5]);
  orbit(1.26, -.29, "#7fa6f343");
  ctx.setLineDash([]);

  for (const [x, y, color] of [[-1.62,.69,"#a880ed"],[1.62,-.43,"#c2d9ff"],[1.29,.76,"#d3a4fd"],[-1.25,-.78,"#b7c7ff"]] as const) {
    ctx.beginPath();
    ctx.arc(cx + x * unit, cy + y * unit, 2.8, 0, 2 * Math.PI);
    ctx.fillStyle = color;
    ctx.shadowColor = color;
    ctx.shadowBlur = 13;
    ctx.fill();
    ctx.shadowBlur = 0;
  }
  for (const [x, y] of [[-1.73,-.87],[1.64,.55],[1.19,-1.18],[-1.34,1.12]]) {
    const crossX = cx + x * unit;
    const crossY = cy + y * unit;
    ctx.beginPath();
    ctx.moveTo(crossX - 4, crossY); ctx.lineTo(crossX + 4, crossY);
    ctx.moveTo(crossX, crossY - 4); ctx.lineTo(crossX, crossY + 4);
    ctx.strokeStyle = "#b1c8ff76";
    ctx.stroke();
  }

  const back = ring(shield, .96, -.3);
  const outer = ring(shield, 1, .09);
  const bevel = ring(shield, .91, .25);
  const inlay = ring(shield, .83, .258);

  ctx.shadowColor = "#02081ccf";
  ctx.shadowBlur = 23;
  ctx.shadowOffsetY = 13;
  polygon(back, "#1c294e", "#768bc48b");
  ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;

  const faces = shield.map((_, index) => {
    const next = (index + 1) % shield.length;
    const quad = [back[index], back[next], outer[next], outer[index]];
    return { index, next, depth: quad.reduce((sum, item) => sum + item.depth, 0), quad };
  }).sort((left, right) => left.depth - right.depth);
  for (const { index, quad } of faces) {
    const blue = index === 0 || index >= 6;
    polygon(quad, metal(blue
      ? [[0,"#9cadff"],[.38,"#526fba"],[.68,"#1b264e"],[1,"#4f3e85"]]
      : [[0,"#665cc3"],[.53,"#1d2a56"],[.83,"#60439a"],[1,"#b3a2e7"]]), "#a8b8e962", .75);
  }
  for (const { index, next } of faces) {
    polygon([outer[index], outer[next], bevel[next], bevel[index]], metal(
      index === 0 || index >= 6
        ? [[0,"#e2efff"],[.19,"#899fff"],[.42,"#384a87"],[.8,"#775daf"],[1,"#e0c0ff"]]
        : [[0,"#717cb8"],[.35,"#37519a"],[.62,"#775bad"],[1,"#d5b8f9"]]
    ), "#b0c6f496", .9);
  }
  polygon(bevel, metal([[0,"#5f76ba"],[.29,"#2c3966"],[.62,"#16213d"],[1,"#6354a0"]]), "#c2cfffbe", 1.2);
  polygon(inlay, metal([[0,"#324878"],[.32,"#2c3c68"],[.62,"#192845"],[1,"#513967"]]), "#8c9bce7c", .87);
  polygon(ring(shield, .77, .26), null, "#b5c2ff32", .85);
  polygon(ring(shield, .69, .26), null, "#aab7f924", .76);

  for (let index = 0; index < 16; index++) {
    const [a, b] = [point(-.63, -.57 + index * .074, .263), point(.62, -.57 + index * .074, .263)];
    ctx.beginPath();
    ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = index % 4 === 0 ? "#afcafa21" : "#c5d9ff0c";
    ctx.lineWidth = .65;
    ctx.stroke();
  }

  const backing = ring(glyph, .97, .271);
  const top = ring(glyph, .97, .36);
  for (let index = 0; index < glyph.length; index++) {
    const next = (index + 1) % glyph.length;
    polygon([backing[index], backing[next], top[next], top[index]], metal([[0,"#668ae1"],[.5,"#4265b9"],[1,"#9976e6"]]), "#c1d4ff63", .55);
  }
  ctx.shadowColor = "#afadff7b";
  ctx.shadowBlur = 16;
  polygon(top, metal([[0,"#f0f7ff"],[.35,"#d5e3ff"],[.62,"#abb4f8"],[1,"#d9b5ff"]]), "#e1e9ffff", 1.1);
  ctx.shadowBlur = 0;
  for (const [x, y] of [[-.48,-.72],[.48,-.72],[0,.88]]) {
    const dot = point(x, y, .27);
    ctx.beginPath(); ctx.arc(dot.x, dot.y, 1.6, 0, Math.PI * 2);
    ctx.fillStyle = "#cfdefda4"; ctx.fill();
  }
}
