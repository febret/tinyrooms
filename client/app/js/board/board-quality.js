const COARSE_POINTER_QUERY = "(pointer: coarse)";
const SOFTWARE_RENDERER_RE = /swiftshader|llvmpipe|softpipe|software|basic render/i;
const LOW_POWER_RENDERER_RE = /intel.*(uhd graphics|hd graphics)/i;

/**
 * Per-device splat quality tiers. Spark reads these fields into its shader
 * uniforms on every frame, so they are the stable levers for trading splat
 * fill cost against visual softness.
 */
export const SPLAT_QUALITY_PROFILES = Object.freeze({
  high: Object.freeze({
    maxStdDev: Math.sqrt(8),
    minAlpha: 0.5 / 255,
    minPixelRadius: 0,
    maxPixelRadius: 512,
    minSortIntervalMs: 0,
    clipXY: 1.4,
  }),
  medium: Object.freeze({
    maxStdDev: Math.sqrt(6),
    minAlpha: 0.01,
    minPixelRadius: 0.5,
    maxPixelRadius: 320,
    minSortIntervalMs: 50,
    clipXY: 1.2,
  }),
  low: Object.freeze({
    maxStdDev: 1.6,
    minAlpha: 0.04,
    minPixelRadius: 1.5,
    maxPixelRadius: 96,
    minSortIntervalMs: 150,
    clipXY: 1,
    lod: true,
    lodSplatCount: 1000000,
    lodSplatScale: 1,
    lodRenderScale: 1,
  }),
});

const TIER_PIXEL_RATIOS = Object.freeze({ high: 2, medium: 1.5, low: 1 });

/**
 * Build the complete board profile for one quality tier.
 *
 * Phones, tablets, and constrained desktops get a smaller framebuffer cap, a
 * cheaper shadow filter, a 1024px shadow map, and a cheaper splat profile.
 * Desktop keeps the authored 2x/2048px look and the full splat quality.
 */
export function qualityProfileForTier(tier = "high", coarse = tier !== "high") {
  const profile = SPLAT_QUALITY_PROFILES[tier] || SPLAT_QUALITY_PROFILES.high;
  const resolvedTier = SPLAT_QUALITY_PROFILES[tier] ? tier : "high";
  return {
    tier: resolvedTier,
    coarse,
    maxPixelRatio: TIER_PIXEL_RATIOS[resolvedTier],
    shadowMapSize: resolvedTier === "high" ? 2048 : 1024,
    softShadows: resolvedTier === "high",
    splat: { ...profile },
  };
}

/**
 * Choose the board's GPU quality profile from the device's input class and
 * reported resources. The profile is resolved once per board (with a
 * software-renderer fallback applied after renderer creation); `matchMedia`
 * and `navigator` are injectable for tests.
 */
export function resolveBoardQuality(
  matchMedia = typeof window !== "undefined" ? window.matchMedia?.bind(window) : null,
  navigatorRef = typeof navigator !== "undefined" ? navigator : null,
) {
  let coarse = false;
  try {
    coarse = Boolean(matchMedia?.(COARSE_POINTER_QUERY)?.matches);
  } catch {
    coarse = false;
  }
  const cores = Number(navigatorRef?.hardwareConcurrency) || 0;
  const memory = Number(navigatorRef?.deviceMemory) || 0;
  const constrained = (cores > 0 && cores <= 4) || (memory > 0 && memory <= 4);
  const tier = constrained ? "low" : coarse ? "medium" : "high";
  return qualityProfileForTier(tier, coarse);
}

/** Read the unmasked WebGL renderer string, or an empty string when masked. */
function rendererName(renderer) {
  try {
    const gl = renderer?.getContext?.();
    if (!gl) return "";
    const info = gl.getExtension?.("WEBGL_debug_renderer_info");
    if (!info) return "";
    return String(gl.getParameter?.(info.UNMASKED_RENDERER_WEBGL) ?? "");
  } catch {
    return "";
  }
}

/** True when the WebGL context is a software rasteriser (CI, safe mode, no GPU). */
export function isSoftwareRenderer(renderer) {
  return SOFTWARE_RENDERER_RE.test(rendererName(renderer));
}

/** True for low-power integrated GPUs that need the reduced splat profile. */
export function isIntegratedGpu(renderer) {
  return LOW_POWER_RENDERER_RE.test(rendererName(renderer));
}
