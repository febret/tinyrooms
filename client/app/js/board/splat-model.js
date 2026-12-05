// Gaussian-splat prop support.
//
// Splat props are authored like model props (`render_kind: splat`, a `.spz` or
// `.ply` model) but render through Spark's splat rasterizer instead of
// GLTFLoader. Spark is imported lazily so worlds without splats never download
// its renderer. Each board owns one SparkRenderer; every splat prop is a
// SplatMesh normalized to a one-unit footprint so the authored prop scale keeps
// its usual meaning.

import * as THREE from "three";

import { withBase } from "../base-path.js";

export const SPLAT_RENDER_KIND = "splat";
const SPLAT_SUFFIX_RE = /\.(spz|ply)(?=$|[?#])/i;
const NORMALIZE_EXTENT = 1;
const SHADOW_SIZE = 128;

let sparkModulePromise = null;
let shadowTexture = null;

/** True when a normalized prop uses the splat renderer. */
export function isSplatProp(prop) {
  return (prop?.renderKind || prop?.render_kind) === SPLAT_RENDER_KIND;
}

/** True when a model URL points at a Gaussian-splat asset. */
export function isSplatModelUrl(modelUrl) {
  return SPLAT_SUFFIX_RE.test(String(modelUrl || ""));
}

/** Sidecar preview render baked next to a splat, used by library thumbnails. */
export function splatPreviewUrl(modelUrl) {
  return String(modelUrl || "").replace(SPLAT_SUFFIX_RE, ".preview.png");
}

async function loadSpark() {
  if (!sparkModulePromise) sparkModulePromise = import("@sparkjsdev/spark");
  return sparkModulePromise;
}

function shadowMap() {
  if (shadowTexture) return shadowTexture;
  if (typeof document === "undefined" || typeof document.createElement !== "function") {
    shadowTexture = new THREE.DataTexture(new Uint8Array([0, 0, 0, 0]), 1, 1);
    shadowTexture.needsUpdate = true;
    return shadowTexture;
  }
  const canvas = document.createElement("canvas");
  canvas.width = SHADOW_SIZE;
  canvas.height = SHADOW_SIZE;
  const context = canvas.getContext("2d");
  const gradient = context.createRadialGradient(
    SHADOW_SIZE / 2, SHADOW_SIZE / 2, 0,
    SHADOW_SIZE / 2, SHADOW_SIZE / 2, SHADOW_SIZE / 2,
  );
  gradient.addColorStop(0, "rgba(0, 0, 0, 0.62)");
  gradient.addColorStop(0.45, "rgba(0, 0, 0, 0.34)");
  gradient.addColorStop(1, "rgba(0, 0, 0, 0)");
  context.fillStyle = gradient;
  context.fillRect(0, 0, SHADOW_SIZE, SHADOW_SIZE);
  shadowTexture = new THREE.CanvasTexture(canvas);
  shadowTexture.colorSpace = THREE.SRGBColorSpace;
  return shadowTexture;
}

const SPLAT_QUALITY_KEYS = [
  "maxStdDev",
  "minAlpha",
  "minPixelRadius",
  "maxPixelRadius",
  "minSortIntervalMs",
  "clipXY",
  "enableLod",
  "lodSplatCount",
  "lodSplatScale",
  "lodRenderScale",
];

/** Translate a board splat profile into SparkRenderer constructor options. */
export function splatRendererOptions(splatQuality = {}) {
  const options = {};
  for (const key of SPLAT_QUALITY_KEYS) {
    const value = splatQuality?.[key];
    if (Number.isFinite(value)) options[key] = value;
  }
  return options;
}

/**
 * Scale and ground a SplatMesh so its longest axis spans `extent` world units.
 * Returns the resulting local bounds (base at y = 0, centered on x/z).
 *
 * TripoSplat writes its splats Y-down, while Spark and the room board are
 * Y-up; flipping around X makes generated props stand on the floor instead of
 * hanging beneath it. The position below is derived for that flipped frame.
 *
 * Thin vertical props (doors, windows, sconces) are generated with their face
 * normal on X, while the board expects it on Z. When the bounding box is much
 * thinner on X than its other axes, yaw it 90 degrees so the face points into
 * the room instead of showing its edge. Horizontal flat props such as rugs are
 * thin on Y and are deliberately left alone.
 */
export function fitSplatMesh(mesh, extent = NORMALIZE_EXTENT) {
  mesh.updateMatrixWorld(true);
  const bounds = mesh.getBoundingBox();
  const size = bounds.getSize(new THREE.Vector3());
  const longest = Math.max(size.x, size.y, size.z) || 1;
  const thinnest = Math.min(size.x, size.y, size.z);
  const flatVertical = size.x === thinnest && thinnest / longest < 0.3;
  const scale = extent / longest;
  mesh.scale.setScalar(scale);
  mesh.rotation.set(Math.PI, 0, 0);
  if (flatVertical) mesh.rotateOnWorldAxis(new THREE.Vector3(0, 1, 0), Math.PI / 2);
  const transform = new THREE.Matrix4().compose(
    new THREE.Vector3(),
    mesh.quaternion,
    mesh.scale,
  );
  const worldBox = bounds.clone().applyMatrix4(transform);
  const worldSize = worldBox.getSize(new THREE.Vector3());
  const worldCenter = worldBox.getCenter(new THREE.Vector3());
  mesh.position.set(-worldCenter.x, -worldBox.min.y, -worldCenter.z);
  mesh.updateMatrixWorld(true);
  return new THREE.Box3(
    new THREE.Vector3(-worldSize.x / 2, 0, -worldSize.z / 2),
    new THREE.Vector3(worldSize.x / 2, worldSize.y, worldSize.z / 2),
  );
}

function contactShadow(size) {
  const extent = Math.max(0.12, Math.max(size.x, size.z) * 0.9);
  const mesh = new THREE.Mesh(
    new THREE.PlaneGeometry(extent, extent),
    new THREE.MeshBasicMaterial({
      map: shadowMap(),
      transparent: true,
      opacity: 0.55,
      depthWrite: false,
      toneMapped: false,
    }),
  );
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = 0.006;
  mesh.renderOrder = -1;
  mesh.userData.splatShadow = true;
  mesh.userData.noOutline = true;
  return mesh;
}

/**
 * Create the per-board splat runtime. `renderer`, `scene` and `onDirty` belong
 * to the board; the runtime owns the SparkRenderer and every SplatMesh it loads.
 * `splatQuality` is the device-tier profile applied to the renderer.
 */
export function createSplatRuntime({ renderer, scene, onDirty, splatQuality = {} }) {
  let module = null;
  let spark = null;
  let ready = null;
  let disposed = false;
  const meshes = new Set();

  async function ensure() {
    if (spark) return module;
    if (!ready) {
      ready = loadSpark().then(loaded => {
        if (disposed) return null;
        module = loaded;
        spark = new loaded.SparkRenderer({
          renderer,
          onDirty,
          sortRadial: true,
          ...splatRendererOptions(splatQuality),
        });
        spark.name = "splat-renderer";
        scene.add(spark);
        return loaded;
      });
    }
    return ready;
  }

  /** Load a bare SplatMesh for callers that place it themselves. */
  async function createMesh(url, { raycastable = false } = {}) {
    const loaded = await ensure();
    if (!loaded || disposed) throw new Error("Splat renderer is unavailable.");
    const mesh = new loaded.SplatMesh({
      url: withBase(url),
      raycastable,
    });
    await mesh.initialized;
    if (splatQuality?.lod) {
      try {
        // Low-power devices build Spark's tiny LoD tree at load so the
        // renderer can budget total splats instead of drawing every gaussian.
        await mesh.createLodSplats({ quality: false });
      } catch {
        // LoD is an optimisation; keep the full-density mesh if it fails.
      }
    }
    if (disposed) {
      mesh.dispose();
      throw new Error("Splat asset was cancelled.");
    }
    mesh.userData.noFit = true;
    meshes.add(mesh);
    return mesh;
  }

  async function load(prop) {
    const mesh = await createMesh(prop.modelUrl, { raycastable: true });
    mesh.updateMatrixWorld(true);
    const sourceBounds = mesh.getBoundingBox();
    const finite = [...sourceBounds.min.toArray(), ...sourceBounds.max.toArray()].every(Number.isFinite);
    if (sourceBounds.isEmpty() || !finite) {
      mesh.dispose();
      meshes.delete(mesh);
      throw new Error("Splat model has no usable geometry.");
    }
    const normalized = fitSplatMesh(mesh);
    const normalizedSize = normalized.getSize(new THREE.Vector3());

    const group = new THREE.Group();
    group.name = "splat-prop";
    group.add(mesh);
    if (prop.castShadow !== false) group.add(contactShadow(normalizedSize));
    // The camera fitter unions these world-space corners; SplatMesh has no
    // triangle geometry for Box3.setFromObject to measure.
    group.userData.boardBounds = normalized;

    return {
      scene: group,
      scenes: [group],
      animations: [],
      bounds: normalized,
      splat: mesh,
      dispose() {
        meshes.delete(mesh);
        group.removeFromParent();
        mesh.dispose();
        group.traverse(node => {
          if (node !== mesh && node.isMesh) {
            node.geometry?.dispose();
            node.material?.dispose();
          }
        });
      },
    };
  }

  return {
    load,
    createMesh,
    fit(mesh, extent) {
      return fitSplatMesh(mesh, extent);
    },
    invalidate() {
      onDirty?.();
    },
    release(mesh) {
      if (!mesh) return;
      meshes.delete(mesh);
      mesh.dispose();
    },
    get splatCount() {
      return meshes.size;
    },
    get activeSplats() {
      return spark?.activeSplats ?? 0;
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const mesh of meshes) mesh.dispose();
      meshes.clear();
      if (spark) {
        scene.remove(spark);
        spark.dispose();
        spark = null;
      }
      ready = null;
    },
  };
}
