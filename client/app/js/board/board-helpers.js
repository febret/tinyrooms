import * as THREE from "three";
import { createTextProp, isTextProp } from "../text-props.js";
import { createSignProp, createWhiteboardProp, isSurfaceProp, surfaceModelKey } from "../surface-props.js";
import { createExitProp, exitPropModelKey, isExitProp, loadExitTexture, resolveExitFinish } from "../exit-props.js";
import { createWallProp, isWallProp, loadWallTexture, resolveWallStyle, wallPropModelKey } from "../wall-props.js";
import { isSplatProp } from "./splat-model.js";
import { withBase } from "../base-path.js";

export const FLOOR_WIDTH = 12.05;
export const FLOOR_HEIGHT = 10.05;
export const ELEVATION_PER_UNIT = 0.1;
// Board percentage 0..100 spans the visible floor plane, so a prop centered on
// 0 or 100 sits exactly on the room edge.
export const BOARD_X_PER_PERCENT = FLOOR_WIDTH / 100;
export const BOARD_Z_PER_PERCENT = FLOOR_HEIGHT / 100;

const FLOOR_REFERENCE_PX = 768;
const BOARD_IMAGE_AXES = new Map([
  ["tile", [true, true]],
  ["tile-w", [true, false]],
  ["tile-h", [false, true]],
]);

/**
 * Resolve texture wrapping and repeat for a board image style. Tiled axes repeat at the
 * reference density of a 768px board image; `tile-w`/`tile-h` leave the other axis stretched.
 */
export function boardImageRepeat(style, imageWidth, imageHeight) {
  const axes = BOARD_IMAGE_AXES.get(style);
  const width = Number(imageWidth) || 0;
  const height = Number(imageHeight) || 0;
  if (!axes || !width || !height) return null;
  const worldPerPixel = FLOOR_WIDTH / FLOOR_REFERENCE_PX;
  return {
    wrapWidth: axes[0],
    wrapHeight: axes[1],
    repeatX: axes[0] ? FLOOR_WIDTH / (width * worldPerPixel) : 1,
    repeatY: axes[1] ? FLOOR_HEIGHT / (height * worldPerPixel) : 1,
  };
}

/** Convert authoritative [horizontal %, depth %, elevation] into board-space XYZ. */
export function boardPosition([x = 50, y = 50, z = 0] = []) {
  return [(x - 50) * BOARD_X_PER_PERCENT, z * ELEVATION_PER_UNIT, (y - 50) * BOARD_Z_PER_PERCENT];
}

/**
 * Convert an authored prop rotation (degrees, as stored by the server, room
 * YAML, and the room editor) into the radians Three.js expects.
 */
export function propRotationRadians(rotation) {
  const source = Array.isArray(rotation) ? rotation : [0, 0, 0];
  return [0, 1, 2].map(index => {
    const degrees = Number(source[index]);
    return Number.isFinite(degrees) ? (degrees * Math.PI) / 180 : 0;
  });
}

/** Unlink a subtree from its parent without touching GPU resources. */
export function detachBoardTree(roots) {
  for (const root of Array.isArray(roots) ? roots : [roots]) {
    if (!root) continue;
    root.parent?.remove(root);
    // Detaching inside the walk mutates the parent's `children` array while
    // `traverse` holds a cached length, so it walks past the shifted list and
    // dereferences undefined. Snapshot the nodes first, then unlink them.
    const nodes = [];
    root.traverse(node => nodes.push(node));
    for (const node of nodes) node.parent?.remove(node);
  }
}

/**
 * Dispose each owned GPU resource once, including GLTF ImageBitmaps and unshared materials.
 *
 * Only call this for subtrees that own their resources. Floors and cards draw
 * on geometry, material and texture caches shared across instances, so
 * disposing them would pull the GPU buffers out from under every other copy;
 * use {@link detachBoardTree} for those. Prop models own their geometry and
 * materials (parsed per instance) but share their textures through
 * `shareModelTextures`, so they pass ``textures: false`` to keep the canonical
 * uploads alive.
 */
export function disposeBoardTree(roots, { textures: disposeTextures = true } = {}) {
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  const images = new Set();
  const skeletons = new Set();
  for (const root of Array.isArray(roots) ? roots : [roots]) {
    if (!root) continue;
    root.traverse(node => {
      if (node.geometry) geometries.add(node.geometry);
      if (node.skeleton) skeletons.add(node.skeleton);
      if (node.material) {
        for (const item of Array.isArray(node.material) ? node.material : [node.material]) materials.add(item);
      }
    });
  }
  for (const item of materials) {
    if (disposeTextures) {
      for (const value of Object.values(item)) {
        if (value?.isTexture) textures.add(value);
      }
    }
    item.dispose();
  }
  if (disposeTextures) {
    for (const texture of textures) {
      for (const image of Array.isArray(texture.source?.data) ? texture.source.data : [texture.source?.data]) {
        if (image?.close) images.add(image);
      }
      texture.dispose();
    }
    for (const image of images) image.close();
  }
  for (const geometry of geometries) geometry.dispose();
  for (const skeleton of skeletons) skeleton.dispose();
}

/** Fit visible mesh bounds, preserving orbit direction and reserving an optional bottom UI inset. */
export function fitBoardCamera(camera, controls, root, {
  resetDirection = false, width = 1000, height = width / camera.aspect, bottomInset = 0,
} = {}) {
  root.updateMatrixWorld(true);
  const corners = [];
  const addCorners = (box, matrix) => {
    for (const x of [box.min.x, box.max.x]) {
      for (const y of [box.min.y, box.max.y]) {
        for (const z of [box.min.z, box.max.z]) {
          corners.push(new THREE.Vector3(x, y, z).applyMatrix4(matrix));
        }
      }
    }
  };
  root.traverseVisible(object => {
    // Skydomes, cycloramas, and splat meshes must not zoom the camera out:
    // splat objects expose no meaningful triangle bounds (their parent record
    // carries `boardBounds` instead).
    if (object.userData?.noFit || object.isSplatMesh) return;
    // Splat props carry their measured splat bounds because they have no mesh
    // geometry for Box3.setFromObject to measure.
    const custom = object.userData?.boardBounds;
    if (custom?.isBox3) addCorners(custom, object.matrixWorld);
    if (!object.isMesh || !object.geometry) return;
    object.geometry.computeBoundingBox();
    const local = object.geometry.boundingBox;
    if (!local || local.isEmpty()) return;
    addCorners(local, object.matrixWorld);
  });
  if (!corners.length) return;
  const bounds = new THREE.Box3().setFromPoints(corners);
  const direction = camera.position.clone().sub(controls.target).normalize();
  if (resetDirection) {
    const elevation = THREE.MathUtils.degToRad(camera.aspect > 1 ? 56 : 66);
    direction.set(0, Math.sin(elevation), Math.cos(elevation));
  }
  const center = bounds.getCenter(new THREE.Vector3());
  const side = Math.max(6, width * 0.015);
  const top = 12;
  const bottom = Math.min(bottomInset, height * 0.4) + 8;
  camera.clearViewOffset();
  controls.target.copy(center);
  camera.far = Math.max(1000, bounds.getSize(new THREE.Vector3()).length() * 200);
  camera.updateProjectionMatrix();
  const projectedPoint = new THREE.Vector3();
  const projectedBounds = distance => {
    camera.position.copy(center).addScaledVector(direction, distance);
    camera.lookAt(center);
    camera.updateMatrixWorld();
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const corner of corners) {
      projectedPoint.copy(corner).project(camera);
      if (projectedPoint.z < -1 || projectedPoint.z >= 1) return null;
      const x = (projectedPoint.x + 1) * width / 2;
      const y = (1 - projectedPoint.y) * height / 2;
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minY = Math.min(minY, y);
      maxY = Math.max(maxY, y);
    }
    return { minX, maxX, minY, maxY };
  };
  let near = camera.near;
  let far = camera.far / 4;
  for (let iteration = 0; iteration < 28; iteration += 1) {
    const distance = (near + far) / 2;
    const projected = projectedBounds(distance);
    if (projected && projected.maxX - projected.minX <= width - side * 2
      && projected.maxY - projected.minY <= height - top - bottom) far = distance;
    else near = distance;
  }
  const projected = projectedBounds(far * 1.005);
  if (projected) {
    camera.setViewOffset(width, height,
      (projected.minX + projected.maxX - width) / 2,
      (projected.minY + projected.maxY - height - top + bottom) / 2,
      width, height);
  }
  controls.minDistance = Math.max(3, far * 0.4);
  controls.maxDistance = Math.max(80, far * 3);
}

/** Ease records toward their authoritative targets; snap when motion is reduced. */
export function advanceRecords(records, delta, reducedMotion, smoothing = 9) {
  const alpha = 1 - Math.exp(-delta * smoothing);
  for (const record of records) {
    const target = record.target;
    if (!target || record.group.position.equals(target)) continue;
    if (reducedMotion) {
      record.group.position.copy(target);
    } else {
      record.group.position.lerp(target, alpha);
      if (record.group.position.distanceToSquared(target) < 1e-6) record.group.position.copy(target);
    }
  }
}

/** Key that captures everything about a prop that requires re-creating its model. */
export function propModelKey(prop) {
  return JSON.stringify([
    prop.propId, prop.modelUrl, prop.label, prop.renderKind || prop.render_kind,
    isTextProp(prop) ? [prop.text?.content, prop.text?.font_id, prop.text?.color] : null,
    isSurfaceProp(prop) ? surfaceModelKey(prop) : null,
    isExitProp(prop) ? exitPropModelKey(prop) : null,
    isWallProp(prop) ? wallPropModelKey(prop) : null,
  ]);
}

/** Load a procedural prop, a GLTF, or a Gaussian splat into one lifecycle. */
export async function loadPropModel(prop, loader, splatRuntime = null) {
  if (isSplatProp(prop)) {
    if (!splatRuntime) throw new Error("Splat renderer is not available.");
    return splatRuntime.load(prop);
  }
  if (isTextProp(prop)) {
    const scene = await createTextProp(prop.text);
    return { scene, scenes: [scene], animations: [] };
  }
  if (isSurfaceProp(prop)) {
    const scene = (prop.renderKind || prop.render_kind) === "sign"
      ? createSignProp(prop)
      : await createWhiteboardProp(prop);
    return { scene, scenes: [scene], animations: [] };
  }
  if (isExitProp(prop)) {
    const finish = resolveExitFinish(prop);
    const texture = await loadExitTexture(finish.texture);
    const scene = createExitProp(prop, texture ? { [finish.texture]: texture } : {});
    return { scene, scenes: [scene], animations: [] };
  }
  if (isWallProp(prop)) {
    const style = resolveWallStyle(prop);
    const texture = await loadWallTexture(style.texture);
    const scene = createWallProp(prop, texture ? { [style.texture]: texture } : {});
    return { scene, scenes: [scene], animations: [] };
  }
  return loader.loadAsync(withBase(prop.modelUrl));
}

/** Reconcile a record map, recreating only when its model recipe changes. */
export function syncRecords(map, items, handlers) {
  const seen = new Set();
  for (const item of items) {
    const key = handlers.keyOf(item);
    seen.add(key);
    const record = map.get(key);
    if (!record) {
      handlers.create(item);
    } else if (record.modelKey !== handlers.modelKeyOf(item)) {
      handlers.remove(key);
      handlers.create(item);
    } else {
      handlers.update(record, item);
    }
  }
  for (const key of [...map.keys()]) {
    if (!seen.has(key)) handlers.remove(key);
  }
}

/** Key of a prop's currently rendered effect set, independent of its model. */
export function propEffectKey(prop) {
  return JSON.stringify([prop.effectSets || {}, prop.activeEffect || ""]);
}

/** Identity of a room card's rendered artwork; position and quantity are handled separately. */
export function cardModelKey(card) {
  return String(card.definition?.imageUrl || "");
}

/** Stable key for an authoritative position triple so unchanged snapshots never restart a tween. */
export function positionKey(position) {
  return `${position?.[0] ?? 50},${position?.[1] ?? 50},${position?.[2] ?? 0}`;
}
