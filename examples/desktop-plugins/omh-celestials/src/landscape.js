// All landmarks share the same right-handed space. +Y points skyward and
// +Z points out of the valley, toward the eye. Pack once for all chat panes.
function createStoneMesh() {
  let data = new Float32Array(7 * 24000), head = 0;
  function vertex(p, col, glow) {
    if (head === data.length) {
      const bigger = new Float32Array(data.length * 2);
      bigger.set(data);
      data = bigger;
    }
    data[head++] = p[0]; data[head++] = p[1]; data[head++] = p[2];
    data[head++] = (col >> 16 & 255) / 255;
    data[head++] = (col >> 8 & 255) / 255;
    data[head++] = (col & 255) / 255;
    data[head++] = p[3] ?? glow;
  }
  function tri(a, b, c, color, glow = 0) {
    vertex(a, color, glow);
    vertex(b, color, glow);
    vertex(c, color, glow);
  }
  function quad(a, b, c, d, color, glow = 0) {
    tri(a, b, c, color, glow);
    tri(a, c, d, color, glow);
  }
  function box(x, y, z, width, height, depth, color, yaw = 0, glow = 0) {
    const c = Math.cos(yaw), s = Math.sin(yaw);
    const at = (i, j, k) => [x + (c * i * width + s * k * depth) / 2,
      y + j * height / 2, z + (c * k * depth - s * i * width) / 2];
    const a = at(-1,-1,1), b = at(1,-1,1), e = at(-1,1,1), f = at(1,1,1);
    const u = at(-1,-1,-1), v = at(1,-1,-1), l = at(-1,1,-1), r = at(1,1,-1);
    quad(a,b,f,e,color,glow);
    quad(v,u,l,r,color,glow);
    quad(u,a,e,l,color,glow);
    quad(b,v,r,f,color,glow);
    quad(e,f,r,l,color,glow);
    quad(a,u,v,b,color,glow);
  }
  function tower(x, y, z, base, tip, height, sides, color, angle = 0, glow = 0) {
    const ring = (i, radius, dy) => [x + Math.cos(angle + i * 2 * Math.PI / sides) * radius,
      y + dy, z + Math.sin(angle + i * 2 * Math.PI / sides) * radius];
    let a = ring(0, base, 0), b = ring(0, tip, height);
    for (let i = 1; i <= sides; i++) {
      const c = ring(i, base, 0), d = ring(i, tip, height);
      if (base) {
        tri(a,b,c,color,glow);
        tri(a,c,[x,y,z],color,glow);
      }
      if (tip) {
        tri(b,d,c,color,glow);
        tri(b,[x,y+height,z],d,color,glow);
      }
      a = c; b = d;
    }
  }
  return { tri, quad, box, tower, finish: () => data.slice(0, head) };
}

function valleyGeometry(mode) {
  const land = createStoneMesh(), town = createStoneMesh();
  const day = mode === 2, coast = mode === 1;
  let seed = 19465 + 713 * mode;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  const { sin, cos, abs, exp } = Math;
  function pine(mesh, x, y, z, h, color) {
    const top = [x, y + h, z];
    for (let i = 0; i < 4; i++) {
      const a = 1.571 * i + x, k = 0.155 * h;
      mesh.tri([x + cos(a) * k,y,z + sin(a) * k],
        [x - sin(a) * k,y,z + cos(a) * k],top,color);
    }
  }
  // Rows are sampled in projected space, then unprojected to keep detail
  // in the distant folds. A ridge has a windward face and a gentler scree slope.
  const ranges = coast ? [
    [-1550, .64, .047], [-740, .666, .032], [-320, .693, .029],
  ] : [
    [-2080, .644, .048], [-1280, .684, .073], [-755, .726, .061],
    [-365, .793, .071], [146, .90, .081], [395, .993, .125],
  ];
  const anchor = coast ? .68 : day ? .79 : .81;
  const palette = day ? [0xc5d7ef,0xc4d2e5,0xb1c8e3,0x7593b8,0x57789d,0x405880] :
    [0xacc6fc,0x94aff0,0x7183ce,0x435b9b,0x202e5e,0x101937];
  for (let j = 0; j < ranges.length; j++) {
    const [z0, base, amp] = ranges[j];
    const phase = j * 4.97 + mode * .55;
    const nx = 203, nz = coast ? 7 : 12;
    let last = [], wander = 0;
    const rough = Array.from({length: nx + 1}, () => (wander = .68 * wander + (random() - .5) * .21));
    for (let k = 0; k <= nz; k++) {
      const row = [];
      for (let i = 0; i <= nx; i++) {
        const u = i / nx * 1.24 - .12, t = k / nz;
        const q = (7.7 + j * .59) * u + phase;
        const ridge = .18 + .034 * cos(2.2 * q) + .026 * sin(5.1 * q);
        const face = t - ridge;
        const dist = (1000 - z0) * (1 - face * .285);
        const z = 1000 - dist;
        const v = q + face * (.57 + .51 * sin(2.83 * q));
        const valley = .55 * sin(v) - .24 * cos(2.15 * v) +
          .15 * abs(sin(4.7 * v)) + .051 * sin(9 * v) + .42 * rough[i];
        const bank = j < 4 ? 0 : 1.05 * exp(-(((u - .48) * 3.6) ** 2));
        const slope = abs(face) ** 1.45;
        const silhouette = base + (k === nz && j === ranges.length - 1 ? .34 : 0) + amp * (valley + bank + .26 * abs(sin(v * 4 + t * 3)) * face)
          + slope * (coast ? .136 : .261) + (random() - .5) * .0019;
        const projection = dist * .001;
        const x = ((u - .5) * 1236 + (random() - .5) * 3.4) * projection;
        const y = 165 - (165 + (silhouette - anchor) * 840) * projection;
        // A negative fourth component marks a slope. The interpolated value
        // is distance below its own crest, independent of the camera.
        row.push([x,y,z,-.01 - Math.min(1, slope * 2.95)]);
        if (k && i) {
          land.quad(last[i-1], last[i], row[i], row[i-1], palette[j]);
          if (!coast && j >= 3 && k > 1 && k < 7) {
            const density = .52 + .48 * sin(8 * q);
            if (random() < density * .74)
              pine(land, x, y - 3, z, 5 + (j - 2) * (3 + random() * 6), day ? 0x49658c : 0x121e43);
            if (!day && j === 3 && k < 7 && random() < (.1 + .13 * sin(u * 51))) {
              for (let n = 0; n < 5; n++) {
                const xx = x + (random() - .5) * 38, yy = y + random() * 6;
                land.tri([xx,yy,z],[xx + 2,yy,z],[xx+.7,yy+2,z],0xffdfad,.9);
              }
            }
          }
        }
      }
      last = row;
    }
  }
  if (!coast) {
    // Basalt outcrop. Uneven concentric cross-sections break into long,
    // vertical flutes, with a shoulder of trees at the edge of the plateau.
    const facets = 108, offsets = Array.from({length:facets}, () => random() - .5);
    const stone = day ? [0x96a8c3,0x92a7c6,0xc8d5df,0x6a80a6] :
      [0x354978,0x344474,0x4e659d,0x263867];
    let prev;
    for (let band = 0; band < 11; band++) {
      const row = [];
      for (let i = 0; i < facets; i++) {
        const a = 2 * Math.PI * i / facets;
        const y = band === 0 ? -1 : -(band ** 1.45 * 7.6 + random() * 5);
        const r = 1.02 + offsets[i] * .14 + .084 * sin(5 * a) + .02 * sin(17 * a)
          + band ** 1.65 * .026 + random() * .048;
        const x = 118 * r * cos(a) - y * .27;
        const z = 68 * r * sin(a);
        row.push([x, y, z]);
        if (band === 1 && random() < .58)
          pine(town, x * 1.016, y - 5, z * 1.026, 9 + random() * 24, day ? 0x486783 : 0x1c3062);
      }
      for (let i = 0; i < facets; i++) {
        const j = (i + 1) % facets;
        if (prev) town.quad(prev[i],prev[j],row[j],row[i],stone[Math.floor(random() * 4)]);
        else town.tri([0,-1,0], row[i], row[j],stone[0]);
      }
      prev = row;
    }
  }
  [buildCitadel,buildHarbor,buildSanctuary][mode](town);
  const buildings = town.finish();
  // Keep the landmark and the rock on the same foundation when changing
  // the point of view. A three-quarter view reveals the depth of the colonnade.
  const yaw = day ? .39 : coast ? .035 : .115;
  for (let i = 0; i < buildings.length; i += 7) {
    const x = buildings[i], z = buildings[i + 2];
    buildings[i] = cos(yaw) * x + sin(yaw) * z;
    buildings[i + 2] = cos(yaw) * z - sin(yaw) * x;
  }
  return { land: land.finish(), town: buildings };
}
