import * as THREE from "three";
import { GLTFLoader } from "../../vendor/three/examples/jsm/loaders/GLTFLoader.js";
import { disposeBoardTree } from "../board/board-helpers.js";
import { createSplatRuntime, SPLAT_RENDER_KIND } from "../board/splat-model.js";
import { isIntegratedGpu, isSoftwareRenderer, qualityProfileForTier, resolveBoardQuality } from "../board/board-quality.js";
import { createViewerStage } from "../viewer-stage.js";
import { withBase } from "../base-path.js";

const loader = new GLTFLoader();

/** Create one small WebGL model viewer bound to a canvas. */
function createModelViewer({ canvas, modelUrl, scale, renderKind, splatQuality, interactive, reducedMotion }) {
  const stage = createViewerStage({ canvas, interactive });
  const effectiveSplatQuality = isSoftwareRenderer(stage.renderer) || isIntegratedGpu(stage.renderer)
    ? qualityProfileForTier("low").splat
    : splatQuality;

  let disposed = false;
  let modelScenes = [];
  let splatRuntime = null;

  function loadSplat() {
    splatRuntime = createSplatRuntime({
      renderer: stage.renderer,
      scene: stage.scene,
      splatQuality: effectiveSplatQuality,
      onDirty: stage.invalidate,
    });
    splatRuntime.createMesh(modelUrl, { raycastable: interactive }).then(mesh => {
      if (disposed) return;
      // Normalize the splat to one unit and ground it, then apply the authored
      // prop scale so the inspector frames it like an equivalent GLB.
      const bounds = splatRuntime.fit(mesh, 1);
      const size = bounds.getSize(new THREE.Vector3());
      const displayWidth = Math.max(size.x, size.z, 0.5) * scale;
      const displayHeight = Math.max(size.y, 0.5) * scale;
      const visual = new THREE.Group();
      visual.scale.setScalar(scale);
      visual.add(mesh);
      stage.pivot.add(visual);
      stage.addDisposable(visual);
      stage.frame(displayWidth, displayHeight);
      stage.resize();
      stage.renderFrame(0, false);
    }).catch(() => {
      // Keep the empty stage; the surrounding UI still exposes the prop details.
    });
  }

  function loadModel() {
    if (renderKind === SPLAT_RENDER_KIND) {
      loadSplat();
      return;
    }
    loader.load(withBase(modelUrl), gltf => {
      if (disposed) {
        disposeBoardTree(gltf.scenes || [gltf.scene]);
        return;
      }
      const model = gltf.scene;
      const bounds = new THREE.Box3().setFromObject(model);
      if (bounds.isEmpty()) {
        disposeBoardTree(gltf.scenes || [model]);
        return;
      }
      const size = bounds.getSize(new THREE.Vector3()).multiplyScalar(scale);
      const displayWidth = Math.max(size.x, size.z, 0.5);
      const displayHeight = Math.max(size.y, 0.5);
      const center = bounds.getCenter(new THREE.Vector3());
      const visual = new THREE.Group();
      visual.scale.setScalar(scale);
      visual.position.set(-center.x * scale, -bounds.min.y * scale, -center.z * scale);
      visual.add(model);
      model.traverse(node => {
        if (node.isMesh) node.castShadow = node.receiveShadow = false;
      });
      stage.pivot.add(visual);
      modelScenes = gltf.scenes || [model];
      stage.addDisposable(...modelScenes);
      stage.frame(displayWidth, displayHeight);
      stage.resize();
      stage.renderFrame(0, false);
    });
  }

  loadModel();

  return {
    modelUrl,
    scale,
    renderKind,
    render(delta) {
      stage.renderFrame(delta, !interactive && !reducedMotion);
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      splatRuntime?.dispose();
      splatRuntime = null;
      stage.dispose();
    },
  };
}

/**
 * Keep WebGL model viewers in sync with canvases carrying `data-prop-model`.
 * One shared animation frame drives every mounted viewer.
 */
export function createPropViewerManager() {
  const viewers = new Map();
  const splatQuality = resolveBoardQuality().splat;
  let frame = null;
  let last = 0;
  let paused = false;

  function tick(now) {
    frame = null;
    if (paused) return;
    const delta = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;
    for (const viewer of viewers.values()) viewer.render(delta);
    frame = requestAnimationFrame(tick);
  }

  function start() {
    if (paused || frame !== null) return;
    last = performance.now();
    frame = requestAnimationFrame(tick);
  }

  function stopIfEmpty() {
    if (viewers.size === 0 && frame !== null) {
      cancelAnimationFrame(frame);
      frame = null;
    }
  }

  function setPaused(value) {
    const next = Boolean(value);
    if (next === paused) return;
    paused = next;
    if (paused) {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
    } else if (viewers.size) {
      start();
    }
  }

  function sync(root, reducedMotion) {
    const canvases = [...root.querySelectorAll("canvas[data-prop-model]")];
    // Drop viewers whose canvas left the DOM (views closed or replaced).
    for (const [canvas, viewer] of viewers) {
      if (!canvas.isConnected) {
        viewer.dispose();
        viewers.delete(canvas);
      }
    }
    for (const canvas of canvases) {
      const modelUrl = canvas.dataset.propModel;
      const scale = Number(canvas.dataset.propScale) || 1;
      const renderKind = canvas.dataset.propRenderKind || "model";
      const existing = viewers.get(canvas);
      if (existing && existing.modelUrl === modelUrl && existing.scale === scale
          && existing.renderKind === renderKind) continue;
      existing?.dispose();
      viewers.set(canvas, createModelViewer({
        canvas,
        modelUrl,
        scale,
        renderKind,
        splatQuality,
        interactive: canvas.dataset.propInteractive === "true",
        reducedMotion: Boolean(reducedMotion),
      }));
    }
    if (viewers.size) start();
    else stopIfEmpty();
  }

  function dispose() {
    for (const viewer of viewers.values()) viewer.dispose();
    viewers.clear();
    stopIfEmpty();
  }

  return { sync, setPaused, dispose };
}
