// Gaussian-splat showcase board.
//
// Selected with `board_design: splat-gallery` on a `board_type: diorama` room.
// A themed circular stage frames one large splat centrepiece and any number of
// orbiting satellite splats, with procedural architecture around them: a
// striped carousel canopy, mirrored columns, velvet drapes, bulbs, haze and
// drifting motes. Every look is chosen from `board_design_options`, so one
// module serves each funhouse room without duplicating renderer code.
//
// Options:
//   scene        main splat filename, relative to the room's image directory
//   satellites   [{file, scale, radius, angle, height, speed}] orbiting splats
//   theme        midway | mirror | carousel | parlor
//   decor        bunting | columns | canopy | drapes | none (theme default)
//   size         main splat multiplier (0.4..2.5)
//   radius       stage radius (3.5..6.2)
//   spin         centrepiece spin in degrees/second (-60..60)
//   yaw          starting centrepiece rotation in degrees
//   tilt         centrepiece lean in radians (-0.5..0.5)
//   particles    mote budget (0..4000)
//   bulbs        rim bulbs on/off
//   backdrop     optional baked backdrop image, relative to the room directory

import * as THREE from "three";

import { registerBoardDesign } from "#tinyrooms/board/board-designs/registry.js";

export const SPLAT_GALLERY_DESIGN = "splat-gallery";

const BASE_RADIUS = 5.35;
// Match the core floor top so placed props stand on the stage instead of
// sinking into a raised slab.
const STAGE_TOP = 0.045;
const PLINTH_HEIGHT = 0.28;
const CENTER_HEIGHT = 2.7;

const DEFAULT_DECOR = {
  midway: "bunting",
  mirror: "columns",
  carousel: "canopy",
  parlor: "drapes",
};

const THEMES = {
  midway: {
    sky: "#1b1024", ground: "#2b1520", key: "#ffd7a0", fill: "#7c4dff",
    rim: ["#ff5a5f", "#ffd166"], accent: "#ff9f1c", mote: "#ffd7a1",
    exposure: 1.02, spin: 7, aura: "#ffae52",
  },
  mirror: {
    sky: "#07131a", ground: "#0c2733", key: "#d9fbff", fill: "#6f8cff",
    rim: ["#66e0ff", "#b18cff"], accent: "#a5f3ff", mote: "#c9f7ff",
    exposure: 1.1, spin: 4, aura: "#7fe8ff",
  },
  carousel: {
    sky: "#1d1018", ground: "#2c1711", key: "#ffe2ae", fill: "#ff7a59",
    rim: ["#ff7a59", "#ffe08a"], accent: "#ffb347", mote: "#ffe6b0",
    exposure: 1.04, spin: 9, aura: "#ffd18a",
  },
  parlor: {
    sky: "#120a10", ground: "#190d13", key: "#ffbe86", fill: "#b04a63",
    rim: ["#c94f6d", "#e8b04b"], accent: "#e8b04b", mote: "#ffd9a8",
    exposure: 0.96, spin: 3, aura: "#ff9a5c",
  },
};

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function number(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function color(value, fallback) {
  try {
    return new THREE.Color(value || fallback);
  } catch {
    return new THREE.Color(fallback);
  }
}

function assetUrl(board, name) {
  const clean = String(name || "").trim();
  if (!clean) return "";
  if (/^(?:https?:)?\//.test(clean)) return clean;
  const propset = clean.match(/^propset:([a-z0-9][a-z0-9_-]*)\/(.+)$/i);
  if (propset) {
    // Share a prop-set splat (for example a carousel horse) without copying
    // the multi-megabyte file into the rooms directory.
    return `/assets/propsets/${propset[1]}/${propset[2]}`;
  }
  const base = String(board?.imageUrl || "");
  const roomBase = base.slice(0, base.lastIndexOf("/") + 1);
  if (clean.startsWith("props/")) {
    return base.replace(/\/rooms\/[^/]+$/, `/props/${clean.slice(6)}`);
  }
  return roomBase ? `${roomBase}${clean}` : clean;
}

function makeSoftDot() {
  if (typeof document === "undefined" || typeof document.createElement !== "function") {
    const texture = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
    texture.needsUpdate = true;
    return texture;
  }
  const size = 64;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  const gradient = context.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  gradient.addColorStop(0, "rgba(255,255,255,1)");
  gradient.addColorStop(0.35, "rgba(255,255,255,0.7)");
  gradient.addColorStop(1, "rgba(255,255,255,0)");
  context.fillStyle = gradient;
  context.fillRect(0, 0, size, size);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function makeStageTexture(palette, theme) {
  if (typeof document === "undefined" || typeof document.createElement !== "function") return null;
  const size = 1024;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  const center = size / 2;
  const base = color(palette[0], "#3b2520");
  const accent = color(theme.accent, "#ffb347");
  const deep = color(palette[2], "#241016");
  const gradient = context.createRadialGradient(center, center, 0, center, center, center);
  gradient.addColorStop(0, `#${base.getHexString()}`);
  gradient.addColorStop(0.55, `#${deep.clone().multiplyScalar(0.62).getHexString()}`);
  gradient.addColorStop(1, `#${base.clone().multiplyScalar(0.4).getHexString()}`);
  context.fillStyle = gradient;
  context.fillRect(0, 0, size, size);

  context.translate(center, center);
  for (let ring = 1; ring <= 7; ring += 1) {
    context.beginPath();
    context.arc(0, 0, (ring / 7) * center, 0, Math.PI * 2);
    context.strokeStyle = ring % 2
      ? `rgba(255,255,255,0.12)`
      : `rgba(0,0,0,0.18)`;
    context.lineWidth = ring === 7 ? 10 : 4;
    context.stroke();
  }
  const spokes = 32;
  for (let index = 0; index < spokes; index += 1) {
    const angle = (index / spokes) * Math.PI * 2;
    context.beginPath();
    context.moveTo(Math.cos(angle) * center * 0.16, Math.sin(angle) * center * 0.16);
    context.lineTo(Math.cos(angle) * center * 0.98, Math.sin(angle) * center * 0.98);
    context.strokeStyle = index % 2 ? `rgba(0,0,0,0.15)` : `rgba(255,255,255,0.07)`;
    context.lineWidth = 3;
    context.stroke();
  }
  context.beginPath();
  context.arc(0, 0, center * 0.16, 0, Math.PI * 2);
  context.fillStyle = `#${accent.clone().multiplyScalar(0.5).getHexString()}`;
  context.fill();

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
}

function makeStripeTexture(theme) {
  if (typeof document === "undefined" || typeof document.createElement !== "function") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 128;
  const context = canvas.getContext("2d");
  const light = color(theme.rim[1], "#ffe08a");
  const dark = color(theme.rim[0], "#ff5a5f");
  const stripe = canvas.width / 16;
  for (let index = 0; index < 16; index += 1) {
    context.fillStyle = `#${(index % 2 ? light : dark).getHexString()}`;
    context.fillRect(index * stripe, 0, stripe, canvas.height);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.RepeatWrapping;
  texture.repeat.x = 2;
  return texture;
}

function makeBackdropTexture(theme) {
  if (typeof document === "undefined" || typeof document.createElement !== "function") return null;
  const width = 64;
  const height = 256;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  const gradient = context.createLinearGradient(0, 0, 0, height);
  gradient.addColorStop(0, `#${color(theme.sky, "#120a10").getHexString()}`);
  gradient.addColorStop(0.55, `#${color(theme.ground, "#180d12").getHexString()}`);
  gradient.addColorStop(1, `#${color(theme.ground, "#180d12").multiplyScalar(0.45).getHexString()}`);
  context.fillStyle = gradient;
  context.fillRect(0, 0, width, height);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function makeBackdropMask() {
  if (typeof document === "undefined" || typeof document.createElement !== "function") {
    const texture = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
    texture.needsUpdate = true;
    return texture;
  }
  const size = 256;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  const gradient = context.createRadialGradient(
    size / 2, size / 2, 0,
    size / 2, size / 2, size / 2,
  );
  gradient.addColorStop(0, "#ffffff");
  gradient.addColorStop(0.78, "#ffffff");
  gradient.addColorStop(1, "#000000");
  context.fillStyle = gradient;
  context.fillRect(0, 0, size, size);
  const texture = new THREE.CanvasTexture(canvas);
  return texture;
}

function makeDome(theme, backdropTexture) {
  // Large enough that the fitted camera always sits inside the dome.
  const geometry = new THREE.SphereGeometry(60, 48, 24);
  const material = new THREE.MeshBasicMaterial({
    map: backdropTexture,
    side: THREE.BackSide,
    transparent: true,
    opacity: 0.42,
    depthWrite: false,
    toneMapped: false,
  });
  const dome = new THREE.Mesh(geometry, material);
  dome.renderOrder = -10;
  dome.position.y = 6;
  dome.userData.noFit = true;
  return dome;
}

export function createSplatGalleryBoard({
  board,
  options = {},
  splatRuntime = null,
  camera = null,
  requestShadow = () => {},
  requestFit = () => {},
  setExposure = () => {},
}) {
  const themeName = THEMES[String(options.theme || "")] ? String(options.theme) : "midway";
  const theme = THEMES[themeName];
  const decor = String(options.decor || DEFAULT_DECOR[themeName] || "none").trim();
  const palette = Array.isArray(board?.palette) ? board.palette : [];
  const radius = clamp(number(options.radius, BASE_RADIUS), 3.5, 6.2);
  const size = clamp(number(options.size, 1), 0.4, 2.5);
  const spin = clamp(number(options.spin, theme.spin), -60, 60);
  const yaw = clamp(number(options.yaw, 0), -360, 360);
  const tilt = clamp(number(options.tilt, 0), -0.5, 0.5);
  const particles = clamp(Math.round(number(options.particles, 900)), 0, 4000);
  const bulbs = options.bulbs !== false;
  const backdropImage = String(options.backdrop || "").trim();
  const satellites = Array.isArray(options.satellites)
    ? options.satellites.filter(item => item && typeof item === "object").slice(0, 6)
    : [];

  const group = new THREE.Group();
  group.name = "splat-gallery";
  const disposables = new Set();
  const textures = new Set();
  const satellitesState = [];
  const own = resource => {
    if (!resource) return resource;
    if (resource.isMesh || resource.isPoints || resource.isLine) {
      if (resource.geometry) disposables.add(resource.geometry);
      const materials = Array.isArray(resource.material) ? resource.material : [resource.material];
      for (const material of materials) if (material) disposables.add(material);
    } else if (typeof resource.dispose === "function") {
      disposables.add(resource);
    }
    return resource;
  };
  const ownTexture = texture => {
    if (texture) textures.add(texture);
    return texture;
  };

  let roomDark = false;
  let elapsed = 0;
  let disposed = false;
  let bulbMaterial = null;
  let centerPivot = null;
  let centerMesh = null;
  const backdropTarget = new THREE.Vector3();
  const backdropAway = new THREE.Vector3();

  // --- environment ---------------------------------------------------------
  const backdropTexture = ownTexture(makeBackdropTexture(theme));
  const dome = own(makeDome(theme, backdropTexture));
  group.add(dome);

  // The baked room art rides on a camera-facing cyclorama panel instead of the
  // dome: a square painting wrapped around a sphere is unrecognizable at this
  // camera distance, while the panel keeps the whole scene readable.
  let backdropPanel = null;
  if (backdropImage) {
    const panelMaterial = own(new THREE.MeshBasicMaterial({
      transparent: true,
      opacity: 0.92,
      alphaMap: ownTexture(makeBackdropMask()),
      depthWrite: false,
      toneMapped: false,
      side: THREE.DoubleSide,
    }));
    backdropPanel = own(new THREE.Mesh(new THREE.PlaneGeometry(60, 40), panelMaterial));
    backdropPanel.renderOrder = -9;
    backdropPanel.userData.noFit = true;
    group.add(backdropPanel);
    const loader = new THREE.TextureLoader();
    loader.load(assetUrl(board, backdropImage), map => {
      if (disposed) {
        map.dispose();
        return;
      }
      map.colorSpace = THREE.SRGBColorSpace;
      textures.add(map);
      panelMaterial.map = map;
      panelMaterial.needsUpdate = true;
    }, undefined, () => {
      backdropPanel.visible = false;
    });
  }

  // --- stage ---------------------------------------------------------------
  const stageTexture = ownTexture(makeStageTexture(palette, theme));
  const stageMaterial = own(new THREE.MeshStandardMaterial({
    map: stageTexture,
    color: "#ffffff",
    roughness: 0.62,
    metalness: 0.18,
  }));
  const stage = own(new THREE.Mesh(
    new THREE.CylinderGeometry(radius, radius * 0.97, 0.12, 96, 1),
    stageMaterial,
  ));
  stage.position.y = STAGE_TOP - 0.06;
  stage.receiveShadow = true;
  group.add(stage);

  const rimColor = color(theme.rim[0], "#ff5a5f");
  const rimTone = color(theme.rim[1], "#ffd166");
  const rimMaterial = own(new THREE.MeshStandardMaterial({
    color: rimColor,
    emissive: rimColor,
    emissiveIntensity: 1.6,
    roughness: 0.32,
    metalness: 0.55,
  }));
  const rim = own(new THREE.Mesh(new THREE.TorusGeometry(radius * 0.995, 0.055, 12, 128), rimMaterial));
  rim.rotation.x = Math.PI / 2;
  rim.position.y = STAGE_TOP + 0.012;
  group.add(rim);

  const underRing = own(new THREE.Mesh(
    new THREE.TorusGeometry(radius * 0.82, 0.03, 8, 96),
    own(new THREE.MeshStandardMaterial({
      color: rimTone, emissive: rimTone, emissiveIntensity: 1.1,
      roughness: 0.4, metalness: 0.4,
    })),
  ));
  underRing.rotation.x = Math.PI / 2;
  underRing.position.y = STAGE_TOP + 0.007;
  group.add(underRing);

  if (bulbs) {
    const count = 28;
    const geometry = own(new THREE.SphereGeometry(0.062, 10, 8));
    bulbMaterial = own(new THREE.MeshBasicMaterial({ color: rimTone, toneMapped: false }));
    const mesh = own(new THREE.InstancedMesh(geometry, bulbMaterial, count));
    const matrix = new THREE.Matrix4();
    for (let index = 0; index < count; index += 1) {
      const angle = (index / count) * Math.PI * 2;
      matrix.makeTranslation(Math.cos(angle) * radius, STAGE_TOP + 0.075, Math.sin(angle) * radius);
      mesh.setMatrixAt(index, matrix);
    }
    mesh.instanceMatrix.needsUpdate = true;
    group.add(mesh);
  }

  // --- theme architecture --------------------------------------------------
  function addMirrorColumns() {
    const count = 8;
    const columnMaterial = own(new THREE.MeshStandardMaterial({
      color: "#bfe9f4", metalness: 0.95, roughness: 0.08,
      emissive: rimColor, emissiveIntensity: 0.22,
    }));
    const bandMaterial = own(new THREE.MeshStandardMaterial({
      color: rimTone, emissive: rimTone, emissiveIntensity: 1.4,
      metalness: 0.7, roughness: 0.25,
    }));
    for (let index = 0; index < count; index += 1) {
      const angle = (index / count) * Math.PI * 2 + 0.2;
      const height = 2.6 + (index % 2) * 0.75;
      const column = own(new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.16, height, 10), columnMaterial));
      column.position.set(Math.cos(angle) * (radius + 0.28), height / 2 + 0.28, Math.sin(angle) * (radius + 0.28));
      group.add(column);
      const band = own(new THREE.Mesh(new THREE.TorusGeometry(0.15, 0.025, 8, 24), bandMaterial));
      band.rotation.x = Math.PI / 2;
      band.position.copy(column.position).setY(height + 0.3);
      group.add(band);
    }
  }

  function addCarouselCanopy() {
    const canopyRadius = radius * 0.92;
    const stripe = ownTexture(makeStripeTexture(theme));
    const canopyMaterial = own(new THREE.MeshStandardMaterial({
      map: stripe, side: THREE.DoubleSide, roughness: 0.7, metalness: 0.05,
    }));
    const canopy = own(new THREE.Mesh(new THREE.ConeGeometry(canopyRadius, 1.5, 32, 1, true), canopyMaterial));
    canopy.position.y = 4.1;
    group.add(canopy);
    const fringe = own(new THREE.Mesh(
      new THREE.TorusGeometry(canopyRadius, 0.06, 8, 96),
      own(new THREE.MeshStandardMaterial({
        color: rimTone, emissive: rimTone, emissiveIntensity: 1.5,
        metalness: 0.6, roughness: 0.3,
      })),
    ));
    fringe.rotation.x = Math.PI / 2;
    fringe.position.y = 3.36;
    group.add(fringe);
    const pole = own(new THREE.Mesh(
      new THREE.CylinderGeometry(0.07, 0.09, 3.6, 12),
      own(new THREE.MeshStandardMaterial({ color: "#e8c47a", metalness: 0.8, roughness: 0.25 })),
    ));
    pole.position.y = 1.95;
    group.add(pole);
  }

  function addMidwayDecor() {
    const stripe = ownTexture(makeStripeTexture(theme));
    const poleMaterial = own(new THREE.MeshStandardMaterial({
      map: stripe, roughness: 0.72, metalness: 0.05,
    }));
    const count = 6;
    for (let index = 0; index < count; index += 1) {
      const angle = (index / count) * Math.PI * 2 + 0.35;
      const pole = own(new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.12, 3.1, 10), poleMaterial));
      pole.position.set(Math.cos(angle) * (radius + 0.3), 1.55, Math.sin(angle) * (radius + 0.3));
      group.add(pole);
      const cap = own(new THREE.Mesh(
        new THREE.SphereGeometry(0.14, 10, 8),
        own(new THREE.MeshStandardMaterial({
          color: rimTone, emissive: rimTone, emissiveIntensity: 1.6,
          metalness: 0.6, roughness: 0.3,
        })),
      ));
      cap.position.set(pole.position.x, 3.16, pole.position.z);
      group.add(cap);
    }
    const garland = own(new THREE.Mesh(
      new THREE.TorusGeometry(radius + 0.3, 0.009, 6, 160),
      own(new THREE.MeshStandardMaterial({
        color: "#3a2a24", roughness: 0.85, metalness: 0.1,
      })),
    ));
    garland.rotation.x = Math.PI / 2;
    garland.position.y = 2.86;
    group.add(garland);
    const flagColors = [rimColor, rimTone];
    const flagCount = 24;
    for (let colorIndex = 0; colorIndex < flagColors.length; colorIndex += 1) {
      const flagsInSet = flagCount / flagColors.length;
      const geometry = own(new THREE.ConeGeometry(0.16, 0.42, 4));
      const material = own(new THREE.MeshStandardMaterial({
        color: flagColors[colorIndex],
        emissive: flagColors[colorIndex],
        emissiveIntensity: 0.18,
        roughness: 0.6,
      }));
      const flags = own(new THREE.InstancedMesh(geometry, material, flagsInSet));
      const matrix = new THREE.Matrix4();
      for (let index = 0; index < flagsInSet; index += 1) {
        const step = index * 2 + colorIndex;
        const angle = (step / flagCount) * Math.PI * 2;
        matrix.compose(
          new THREE.Vector3(Math.cos(angle) * (radius + 0.3), 2.64, Math.sin(angle) * (radius + 0.3)),
          new THREE.Quaternion().setFromEuler(new THREE.Euler(Math.PI, -angle, 0)),
          new THREE.Vector3(1, 1, 1),
        );
        flags.setMatrixAt(index, matrix);
      }
      flags.instanceMatrix.needsUpdate = true;
      group.add(flags);
    }
  }

  function addParlorDrapes() {
    const drapeMaterial = own(new THREE.MeshStandardMaterial({
      color: "#4b1224", roughness: 0.92, metalness: 0.02, side: THREE.DoubleSide,
    }));
    const trimMaterial = own(new THREE.MeshStandardMaterial({
      color: rimTone, emissive: rimTone, emissiveIntensity: 1.1,
      metalness: 0.55, roughness: 0.35,
    }));
    const count = 12;
    for (let index = 0; index < count; index += 1) {
      const angle = (index / count) * Math.PI * 2;
      const drape = own(new THREE.Mesh(new THREE.PlaneGeometry(0.9, 3.4, 4, 10), drapeMaterial));
      const distance = radius + 0.42;
      drape.position.set(Math.cos(angle) * distance, 1.9, Math.sin(angle) * distance);
      drape.rotation.y = -angle + Math.PI / 2;
      group.add(drape);
      const tassel = own(new THREE.Mesh(new THREE.SphereGeometry(0.07, 8, 6), trimMaterial));
      tassel.position.set(Math.cos(angle) * distance, 3.55, Math.sin(angle) * distance);
      group.add(tassel);
    }
  }

  if (decor === "bunting") addMidwayDecor();
  if (decor === "columns") addMirrorColumns();
  if (decor === "canopy") addCarouselCanopy();
  if (decor === "drapes") addParlorDrapes();

  // --- motes ---------------------------------------------------------------
  let moteField = null;
  let moteBase = null;
  if (particles > 0) {
    const positions = new Float32Array(particles * 3);
    const seeds = new Float32Array(particles);
    let seed = 0x1f2e3d4c;
    const random = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    for (let index = 0; index < particles; index += 1) {
      const angle = random() * Math.PI * 2;
      const distance = Math.sqrt(random()) * (radius + 1.6);
      positions[index * 3] = Math.cos(angle) * distance;
      positions[index * 3 + 1] = 0.2 + random() * 4.6;
      positions[index * 3 + 2] = Math.sin(angle) * distance;
      seeds[index] = random() * Math.PI * 2;
    }
    const geometry = own(new THREE.BufferGeometry());
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    moteBase = positions.slice();
    const material = own(new THREE.PointsMaterial({
      color: color(theme.mote, "#ffd7a1"),
      map: ownTexture(makeSoftDot()),
      size: 0.075,
      transparent: true,
      opacity: 0.75,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      sizeAttenuation: true,
      toneMapped: false,
    }));
    moteField = own(new THREE.Points(geometry, material));
    moteField.userData.seeds = seeds;
    group.add(moteField);
  }

  // --- lights --------------------------------------------------------------
  const keyLight = new THREE.PointLight(color(theme.rim[1], "#ffd166"), 18, 14, 1.6);
  keyLight.position.set(0, 4.8, 0);
  group.add(keyLight);
  const rimLight = new THREE.PointLight(color(theme.rim[0], "#ff5a5f"), 12, 12, 1.7);
  rimLight.position.set(radius * 0.7, 2.2, -radius * 0.4);
  group.add(rimLight);
  const fillLight = new THREE.PointLight(color(theme.fill, "#7c4dff"), 7, 11, 1.8);
  fillLight.position.set(-radius * 0.6, 1.6, radius * 0.55);
  group.add(fillLight);

  // --- plinth and centrepiece ---------------------------------------------
  const plinthMaterial = own(new THREE.MeshStandardMaterial({
    color: color(palette[1], "#5b3a2e"), roughness: 0.45, metalness: 0.55,
  }));
  const plinth = own(new THREE.Mesh(
    new THREE.CylinderGeometry(radius * 0.2, radius * 0.24, PLINTH_HEIGHT, 48),
    plinthMaterial,
  ));
  plinth.position.y = STAGE_TOP + PLINTH_HEIGHT / 2;
  plinth.receiveShadow = true;
  group.add(plinth);
  const plinthTrim = own(new THREE.Mesh(
    new THREE.TorusGeometry(radius * 0.205, 0.022, 8, 64),
    own(new THREE.MeshStandardMaterial({
      color: rimTone, emissive: rimTone, emissiveIntensity: 1.3, metalness: 0.6, roughness: 0.3,
    })),
  ));
  plinthTrim.rotation.x = Math.PI / 2;
  plinthTrim.position.y = STAGE_TOP + PLINTH_HEIGHT;
  group.add(plinthTrim);

  const centerStageY = STAGE_TOP + PLINTH_HEIGHT;
  const aura = own(new THREE.Sprite(own(new THREE.SpriteMaterial({
    map: ownTexture(makeSoftDot()),
    color: color(theme.aura, "#ffae52"),
    transparent: true,
    opacity: 0.55,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  }))));
  aura.position.set(0, 1.4, 0);
  aura.scale.set(3.6, 3.6, 1);
  aura.userData.noFit = true;
  group.add(aura);
  centerPivot = new THREE.Group();
  centerPivot.position.y = centerStageY;
  group.add(centerPivot);

  const centerUrl = assetUrl(board, options.scene);
  if (centerUrl && splatRuntime) {
    splatRuntime.createMesh(centerUrl).then(mesh => {
      if (disposed) {
        splatRuntime.release(mesh);
        return;
      }
      const bounds = splatRuntime.fit(mesh, CENTER_HEIGHT * size);
      mesh.userData.boardBounds = bounds;
      centerMesh = mesh;
      centerPivot.add(mesh);
      centerPivot.userData.boardBounds = bounds;
      centerPivot.rotation.z = tilt;
      requestShadow();
      requestFit();
      splatRuntime.invalidate?.();
    }).catch(error => {
      console.warn("[splat-gallery] centrepiece failed to load", error);
    });
  }

  // --- satellites ----------------------------------------------------------
  const satelliteUrls = satellites
    .map(item => ({ item, url: assetUrl(board, item.file) }))
    .filter(entry => entry.url);
  satelliteUrls.forEach(({ item, url }, index) => {
    const angle = number(item.angle, (index / Math.max(1, satelliteUrls.length)) * Math.PI * 2);
    const orbit = clamp(number(item.radius, radius * 0.74), radius * 0.35, radius * 0.95);
    const height = clamp(number(item.height, 0.3), 0, 3.5);
    const orbitSpeed = clamp(number(item.speed, 5), -30, 30);
    const scale = clamp(number(item.scale, 0.8), 0.2, 2.4);
    const pivot = new THREE.Group();
    pivot.rotation.y = angle;
    group.add(pivot);
    const arm = new THREE.Group();
    arm.position.set(orbit, height, 0);
    pivot.add(arm);
    const pad = own(new THREE.Mesh(
      new THREE.CircleGeometry(0.34, 24),
      own(new THREE.MeshBasicMaterial({
        color: rimTone, transparent: true, opacity: 0.28,
        depthWrite: false, toneMapped: false,
      })),
    ));
    pad.rotation.x = -Math.PI / 2;
    pad.position.y = -height + STAGE_TOP + 0.006;
    arm.add(pad);
    const state = {
      pivot, arm, mesh: null, orbitSpeed, baseAngle: angle,
      bob: 0.12 + (index % 3) * 0.05, phase: index * 1.7,
    };
    satellitesState.push(state);
    if (!splatRuntime) return;
    splatRuntime.createMesh(url).then(mesh => {
      if (disposed) {
        splatRuntime.release(mesh);
        return;
      }
      const bounds = splatRuntime.fit(mesh, 1.5 * scale);
      mesh.userData.boardBounds = bounds;
      mesh.rotation.y = -angle;
      arm.add(mesh);
      state.mesh = mesh;
      requestShadow();
      requestFit();
      splatRuntime.invalidate?.();
    }).catch(error => {
      console.warn("[splat-gallery] satellite failed to load", error);
    });
  });

  // --- runtime -------------------------------------------------------------
  const daylight = {
    sky: theme.sky,
    ground: theme.ground,
    spriteColor: "#ffffff",
    spriteOpacity: 1,
  };

  function update(delta, { reducedMotion = false } = {}) {
    if (disposed) return { animating: false };
    if (!reducedMotion) elapsed += Math.min(Math.max(delta, 0), 0.1);
    const motion = reducedMotion ? 0 : elapsed;
    if (backdropPanel && camera) {
      const target = backdropTarget.set(0, 1.5, 0);
      const away = backdropAway.copy(camera.position).sub(target);
      if (away.lengthSq() < 1e-4) away.set(0, 0, 1);
      away.normalize();
      backdropPanel.position.copy(target).addScaledVector(away, -32);
      backdropPanel.lookAt(camera.position);
    }
    if (centerPivot) {
      centerPivot.rotation.y = THREE.MathUtils.degToRad(yaw)
        + THREE.MathUtils.degToRad(spin) * motion;
      centerPivot.rotation.z = tilt;
      centerPivot.position.y = centerStageY + Math.sin(motion * 0.9) * 0.035 * (reducedMotion ? 0 : 1);
    }
    for (const state of satellitesState) {
      const angle = state.baseAngle + THREE.MathUtils.degToRad(state.orbitSpeed) * motion;
      state.pivot.rotation.y = angle;
      state.arm.rotation.y = -angle;
      if (state.mesh) {
        state.mesh.position.y = Math.sin(motion * 1.1 + state.phase) * state.bob * (reducedMotion ? 0 : 1);
      }
    }
    if (moteField && !reducedMotion) {
      const position = moteField.geometry.attributes.position;
      const seeds = moteField.userData.seeds;
      for (let index = 0; index < position.count; index += 1) {
        const phase = seeds[index];
        position.array[index * 3 + 1] = moteBase[index * 3 + 1]
          + Math.sin(elapsed * 0.35 + phase) * 0.32;
      }
      position.needsUpdate = true;
      moteField.rotation.y = elapsed * 0.012;
    }
    const flicker = 0.82 + Math.sin(motion * 2.2) * 0.08 + Math.sin(motion * 5.1 + 1.3) * 0.04;
    if (bulbMaterial) bulbMaterial.color.copy(rimTone).multiplyScalar(flicker * (roomDark ? 0.6 : 1));
    rimMaterial.emissiveIntensity = (roomDark ? 0.8 : 1.6) * flicker;
    keyLight.intensity = (roomDark ? 8 : 18) * flicker;
    rimLight.intensity = (roomDark ? 5 : 12) * (0.9 + Math.sin(motion * 1.7) * 0.1);
    fillLight.intensity = roomDark ? 3 : 7;
    return reducedMotion ? { animating: false } : {};
  }

  function setSceneLights(sceneLights) {
    setExposure(roomDark ? theme.exposure * 0.72 : theme.exposure);
    sceneLights.hemisphere.color.set(theme.sky);
    sceneLights.hemisphere.groundColor.set(theme.ground);
    sceneLights.hemisphere.intensity = roomDark ? 0.35 : 0.85;
    sceneLights.sunlight.color.set(theme.key);
    sceneLights.sunlight.intensity = roomDark ? 0.2 : 0.85;
    sceneLights.sunlight.position.set(radius * 0.5, 7.5, radius * 0.55);
    sceneLights.fill.color.set(theme.fill);
    sceneLights.fill.intensity = roomDark ? 0.12 : 0.4;
  }

  return {
    group,
    pickables: [],
    update,
    setSceneLights,
    setRoomDark(value) {
      roomDark = Boolean(value);
    },
    get daylight() {
      return daylight;
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const mesh of [centerMesh, ...satellitesState.map(state => state.mesh)]) {
        if (mesh && splatRuntime) splatRuntime.release(mesh);
      }
      for (const resource of disposables) resource.dispose?.();
      for (const texture of textures) texture.dispose();
      group.clear();
    },
  };
}

registerBoardDesign(SPLAT_GALLERY_DESIGN, createSplatGalleryBoard);
