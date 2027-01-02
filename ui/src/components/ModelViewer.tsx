import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';

export type ViewerMode = 'textured' | 'clay' | 'wireframe';

export interface ViewerRemap {
  roughnessMin?: number;
  roughnessMax?: number;
  metallicMin?: number;
  metallicMax?: number;
  normal?: number;
  ao?: number;
  brightness?: number;
  contrast?: number;
}

const DEFAULT_REMAP: Required<ViewerRemap> = {
  roughnessMin: 0, roughnessMax: 1, metallicMin: 0, metallicMax: 1,
  normal: 1, ao: 1, brightness: 1, contrast: 1,
};

function isIdentityRemap(r: Required<ViewerRemap>): boolean {
  return r.roughnessMin === 0 && r.roughnessMax === 1 && r.metallicMin === 0
    && r.metallicMax === 1 && r.brightness === 1 && r.contrast === 1;
}

/** Remap the packed glTF metallicRoughness texture (G=roughness, B=metallic). */
function remapMrTexture(src: THREE.Texture, r: Required<ViewerRemap>): THREE.Texture {
  const img = src.image as CanvasImageSource | undefined;
  const w = (img as HTMLImageElement)?.naturalWidth || (img as ImageBitmap)?.width || 0;
  const h = (img as HTMLImageElement)?.naturalHeight || (img as ImageBitmap)?.height || 0;
  if (!img || !w || !h) return src;
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) return src;
  ctx.drawImage(img, 0, 0, w, h);
  const id = ctx.getImageData(0, 0, w, h);
  const d = id.data;
  const rspan = r.roughnessMax - r.roughnessMin;
  const mspan = r.metallicMax - r.metallicMin;
  for (let i = 0; i < d.length; i += 4) {
    const g = d[i + 1] / 255;
    const b = d[i + 2] / 255;
    d[i + 1] = Math.max(0, Math.min(255, Math.round((r.roughnessMin + rspan * g) * 255)));
    d[i + 2] = Math.max(0, Math.min(255, Math.round((r.metallicMin + mspan * b) * 255)));
  }
  ctx.putImageData(id, 0, 0);
  const out = new THREE.CanvasTexture(canvas);
  out.flipY = src.flipY;
  out.wrapS = src.wrapS; out.wrapT = src.wrapT;
  out.minFilter = src.minFilter; out.magFilter = src.magFilter;
  out.colorSpace = THREE.NoColorSpace;
  out.needsUpdate = true;
  return out;
}

/** Remap baseColor brightness / contrast around mid-gray. */
function remapBaseTexture(src: THREE.Texture, brightness: number, contrast: number): THREE.Texture {
  const img = src.image as CanvasImageSource | undefined;
  const w = (img as HTMLImageElement)?.naturalWidth || (img as ImageBitmap)?.width || 0;
  const h = (img as HTMLImageElement)?.naturalHeight || (img as ImageBitmap)?.height || 0;
  if (!img || !w || !h) return src;
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) return src;
  ctx.drawImage(img, 0, 0, w, h);
  const id = ctx.getImageData(0, 0, w, h);
  const d = id.data;
  for (let i = 0; i < d.length; i += 4) {
    for (let k = 0; k < 3; k++) {
      let v = d[i + k] / 255;
      v = (v - 0.5) * contrast + 0.5;
      v *= brightness;
      d[i + k] = Math.max(0, Math.min(255, Math.round(v * 255)));
    }
  }
  ctx.putImageData(id, 0, 0);
  const out = new THREE.CanvasTexture(canvas);
  out.flipY = src.flipY;
  out.wrapS = src.wrapS; out.wrapT = src.wrapT;
  out.minFilter = src.minFilter; out.magFilter = src.magFilter;
  out.colorSpace = src.colorSpace;
  out.needsUpdate = true;
  return out;
}

interface Props {
  /** Relative or absolute GLB URL. Empty shows the empty state. */
  url?: string | null;
  /** Run id used to resolve workspace-relative GLBs through the artifact API. */
  runId?: string;
  mode?: ViewerMode;
  /** Live PBR map remap preview multipliers. */
  remap?: ViewerRemap;
  /** 0..2 environment brightness. */
  envIntensity?: number;
  /** degrees, rotates the IBL environment */
  envRotation?: number;
  /** increment to reset the camera to its framed position */
  resetKey?: number;
  /** pixels covered on the right by a panel: centres the model in the left space */
  rightInset?: number;
  className?: string;
  emptyTitle?: string;
  emptyHint?: string;
  label?: string;
}

const CLAY = new THREE.MeshStandardMaterial({
  color: 0xd8d1bf,
  roughness: 0.92,
  metalness: 0.0,
});
const WIRE = new THREE.MeshBasicMaterial({
  color: 0xf2c65c,
  wireframe: true,
});

interface Framing {
  position: THREE.Vector3;
  target: THREE.Vector3;
}

/**
 * Real GLB PBR viewer: orbit controls, IBL environment, clay / wireframe /
 * textured material modes, env intensity + rotation, camera reset.
 * Missing or broken GLBs degrade to a friendly empty/error state.
 */
export default function ModelViewer({
  url,
  mode = 'textured',
  remap,
  envIntensity = 1,
  envRotation = 0,
  resetKey = 0,
  rightInset = 0,
  className = '',
  emptyTitle = 'No 3D preview yet',
  emptyHint = 'A GLB appears here once the pipeline produces one.',
  label,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const stateRef = useRef<{
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    renderer: THREE.WebGLRenderer;
    controls: OrbitControls;
    model: THREE.Object3D | null;
    framing: Framing | null;
    raf: number;
    pmrem: THREE.PMREMGenerator | null;
  } | null>(null);

  const [status, setStatus] = useState<'empty' | 'loading' | 'ready' | 'error'>(
    url ? 'loading' : 'empty',
  );
  const rightInsetRef = useRef(rightInset);
  rightInsetRef.current = rightInset;

  /* ---- scene bootstrap ------------------------------------------ */
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x48453a);

    const camera = new THREE.PerspectiveCamera(45, 1, 0.05, 500);
    camera.position.set(2.2, 1.6, 2.6);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.0;
    container.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.minDistance = 0.2;
    controls.maxDistance = 80;

    scene.add(new THREE.AmbientLight(0xfff3dd, 0.42));
    const key = new THREE.DirectionalLight(0xfff1d8, 1.3);
    key.position.set(5, 9, 6);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0xffdfae, 0.5);
    fill.position.set(-6, 3, -5);
    scene.add(fill);

    const grid = new THREE.GridHelper(20, 40, 0x8a826b, 0x6b6553);
    const gmat = grid.material as THREE.Material;
    gmat.transparent = true;
    gmat.opacity = 0.32;
    scene.add(grid);

    // Image-based lighting from a generated room environment (no CDN/HDR).
    let pmrem: THREE.PMREMGenerator | null = null;
    try {
      pmrem = new THREE.PMREMGenerator(renderer);
      const room = new RoomEnvironment();
      const envTex = pmrem.fromScene(room, 0.04).texture;
      scene.environment = envTex;
      room.traverse((child) => {
        const mesh = child as THREE.Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
      });
    } catch {
      pmrem = null;
    }

    const resize = () => {
      const w = container.clientWidth || 1;
      const h = container.clientHeight || 1;
      camera.aspect = w / h;
      const inset = Math.max(0, rightInsetRef.current);
      if (inset > 1) {
        // Shift the optical centre right so the model is centred in the
        // visible space left of the overlapping workspace panel.
        camera.setViewOffset(w, h, Math.min(inset / 2, w * 0.48), 0, w, h);
      } else {
        camera.clearViewOffset();
      }
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(container);

    let raf = 0;
    const tick = () => {
      controls.update();
      renderer.render(scene, camera);
      raf = requestAnimationFrame(tick);
    };
    tick();

    stateRef.current = {
      scene,
      camera,
      renderer,
      controls,
      model: null,
      framing: null,
      raf,
      pmrem,
    };

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      const st = stateRef.current;
      if (st?.model) disposeObject(st.model);
      st?.pmrem?.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
      stateRef.current = null;
    };
  }, []);

  /* ---- load GLB -------------------------------------------------- */
  useEffect(() => {
    const st = stateRef.current;
    if (!st) return;

    // clear previous model
    if (st.model) {
      st.scene.remove(st.model);
      disposeObject(st.model);
      st.model = null;
    }

    if (!url) {
      setStatus('empty');
      return;
    }

    setStatus('loading');
    let cancelled = false;
    const loader = new GLTFLoader();

    loader.load(
      url,
      (gltf) => {
        if (cancelled) {
          disposeObject(gltf.scene);
          return;
        }
        const root = gltf.scene;

        const box = new THREE.Box3().setFromObject(root);
        const size = box.getSize(new THREE.Vector3());
        const center = box.getCenter(new THREE.Vector3());
        const maxDim = Math.max(size.x, size.y, size.z) || 1;

        // Ground the grid under the model.
        st.scene.children.forEach((child) => {
          if ((child as unknown as { isGridHelper?: boolean }).isGridHelper) {
            child.position.y = box.min.y;
          }
        });

        root.traverse((child) => {
          const mesh = child as THREE.Mesh;
          if (mesh.isMesh && mesh.material) {
            mesh.userData.__ftOriginal = mesh.material;
            mesh.castShadow = false;
            mesh.receiveShadow = false;
            const mat0 = (Array.isArray(mesh.material) ? mesh.material[0] : mesh.material) as THREE.MeshStandardMaterial;
            if (mat0 && (mat0 as THREE.MeshStandardMaterial).isMeshStandardMaterial) {
              mesh.userData.__ftSrcMaps = {
                mr: mat0.roughnessMap ?? mat0.metalnessMap ?? undefined,
                base: mat0.map ?? undefined,
                normalMap: mat0.normalMap ?? undefined,
              };
            }
          }
        });

        st.scene.add(root);
        st.model = root;

        const dist = (maxDim / (2 * Math.tan((cameraFov(st.camera) * Math.PI) / 360))) * 1.46;
        const dir = new THREE.Vector3(1, 0.55, 1).normalize();
        st.framing = {
          position: center.clone().addScaledVector(dir, dist),
          target: center.clone(),
        };
        st.camera.position.copy(st.framing.position);
        st.camera.near = Math.max(dist / 500, 0.01);
        st.camera.far = dist * 40;
        st.camera.updateProjectionMatrix();
        st.controls.target.copy(st.framing.target);
        st.controls.minDistance = maxDim * 0.15;
        st.controls.maxDistance = maxDim * 12;
        st.controls.update();

        setStatus('ready');
      },
      undefined,
      (err) => {
        if (!cancelled) {
          console.error('GLB load failed:', url, err);
          setStatus('error');
        }
      },
    );

    return () => {
      cancelled = true;
    };
  }, [url]);

  /* ---- material mode -------------------------------------------- */
  useEffect(() => {
    const st = stateRef.current;
    if (!st?.model) return;
    st.model.traverse((child) => {
      const mesh = child as THREE.Mesh;
      if (!mesh.isMesh) return;
      const original = mesh.userData.__ftOriginal as
        | THREE.Material | THREE.Material[]
        | undefined;
      if (mode === 'textured' && original) mesh.material = original;
      else if (mode === 'clay') mesh.material = CLAY;
      else if (mode === 'wireframe') mesh.material = WIRE;
    });
  }, [mode, status]);

  /* ---- live PBR map remap preview (exact pixel remap) ------------ */
  const remapKey = [
    remap?.roughnessMin ?? 0, remap?.roughnessMax ?? 1,
    remap?.metallicMin ?? 0, remap?.metallicMax ?? 1,
    remap?.normal ?? 1, remap?.ao ?? 1,
    remap?.brightness ?? 1, remap?.contrast ?? 1,
  ].join(',');
  useEffect(() => {
    const st = stateRef.current;
    if (!st?.model) return;
    const r = { ...DEFAULT_REMAP, ...(remap ?? {}) };
    st.model.traverse((child) => {
      const mesh = child as THREE.Mesh;
      if (!mesh.isMesh) return;
      const original = mesh.userData.__ftOriginal as THREE.Material | undefined;
      if (!original || !(original as THREE.MeshStandardMaterial).isMeshStandardMaterial) return;
      if (mode !== 'textured') return;
      const mat = original as THREE.MeshStandardMaterial;
      const src = mesh.userData.__ftSrcMaps as {
        mr?: THREE.Texture; base?: THREE.Texture; normalMap?: THREE.Texture;
      } | undefined;
      const owned = (mesh.userData.__ftOwnedTextures as THREE.Texture[] | undefined) ?? [];
      for (const t of owned) t.dispose();
      const nextOwned: THREE.Texture[] = [];
      // rough metal
      if (src?.mr) {
        if (isIdentityRemap(r)) {
          mat.roughnessMap = src.mr;
          mat.metalnessMap = src.mr;
        } else {
          const tex = remapMrTexture(src.mr, r);
          if (tex !== src.mr) nextOwned.push(tex);
          mat.roughnessMap = tex;
          mat.metalnessMap = tex;
        }
        mat.roughness = 1;
        mat.metalness = 1;
      }
      // base color
      if (src?.base) {
        if (r.brightness === 1 && r.contrast === 1) mat.map = src.base;
        else {
          const tex = remapBaseTexture(src.base, r.brightness, r.contrast);
          if (tex !== src.base) nextOwned.push(tex);
          mat.map = tex;
        }
      }
      // normal map strength needs the original normal texture (not ao/rough)
      if (src?.normalMap) mat.normalMap = src.normalMap;
      mat.normalScale.set(r.normal, r.normal);
      mat.aoMapIntensity = r.ao;
      mesh.userData.__ftOwnedTextures = nextOwned;
      mat.needsUpdate = true;
    });
  }, [remapKey, mode, status]); // eslint-disable-line react-hooks/exhaustive-deps

  /* ---- environment intensity / rotation -------------------------- */
  useEffect(() => {
    const st = stateRef.current;
    if (!st) return;
    const scene = st.scene as THREE.Scene & {
      environmentIntensity?: number;
      environmentRotation?: THREE.Euler;
    };
    if ('environmentIntensity' in scene) scene.environmentIntensity = envIntensity;
    st.scene.traverse((child) => {
      const light = child as THREE.DirectionalLight;
      if (!light.isDirectionalLight) return;
      if (light.userData.__ftBase == null) light.userData.__ftBase = light.intensity;
      light.intensity = (light.userData.__ftBase as number) * (0.4 + 0.6 * envIntensity);
    });
  }, [envIntensity]);

  useEffect(() => {
    const st = stateRef.current;
    if (!st) return;
    const scene = st.scene as THREE.Scene & { environmentRotation?: THREE.Euler };
    if (scene.environmentRotation) {
      scene.environmentRotation.set(0, (envRotation * Math.PI) / 180, 0);
    }
  }, [envRotation]);

  /* ---- keep the model centred in the space left of the right panel --- */
  useEffect(() => {
    const st = stateRef.current;
    const container = containerRef.current;
    if (!st || !container) return;
    const w = container.clientWidth || 1;
    const h = container.clientHeight || 1;
    st.camera.aspect = w / h;
    const inset = Math.max(0, rightInset);
    if (inset > 1) {
      st.camera.setViewOffset(w, h, Math.min(inset / 2, w * 0.48), 0, w, h);
    } else {
      st.camera.clearViewOffset();
    }
    st.camera.updateProjectionMatrix();
    st.renderer.setSize(w, h, false);
  }, [rightInset, status]);

  /* ---- camera reset --------------------------------------------- */
  useEffect(() => {
    if (resetKey === 0) return;
    const st = stateRef.current;
    if (!st?.framing) return;
    st.camera.position.copy(st.framing.position);
    st.controls.target.copy(st.framing.target);
    st.controls.update();
  }, [resetKey]);

  return (
    <div className={`model-viewer ${className}`}>
      <div className="mv-canvas" ref={containerRef} role="img" aria-label={label ?? '3D model viewer'} />

      {status === 'empty' && (
        <div className="mv-overlay">
          <div className="mv-overlay-icon" aria-hidden="true">⬡</div>
          <p className="mv-overlay-title">{emptyTitle}</p>
          <p className="mv-overlay-hint">{emptyHint}</p>
        </div>
      )}
      {status === 'loading' && (
        <div className="mv-overlay subtle">
          <span className="spinner" aria-hidden="true" />
          <p className="mv-overlay-hint">Loading model…</p>
        </div>
      )}
      {status === 'error' && (
        <div className="mv-overlay">
          <div className="mv-overlay-icon warn" aria-hidden="true">⚠</div>
          <p className="mv-overlay-title">Could not load GLB</p>
          <p className="mv-overlay-hint" title={url ?? ''}>{url}</p>
        </div>
      )}
    </div>
  );
}

function cameraFov(camera: THREE.PerspectiveCamera): number {
  return camera.fov || 45;
}

function disposeObject(root: THREE.Object3D): void {
  root.traverse((child) => {
    const mesh = child as THREE.Mesh;
    if (mesh.geometry) mesh.geometry.dispose();
    const mat = mesh.material as THREE.Material | THREE.Material[] | undefined;
    const skip = (m: THREE.Material) => m === CLAY || m === WIRE;
    if (Array.isArray(mat)) mat.forEach((m) => !skip(m) && m.dispose());
    else if (mat && !skip(mat)) mat.dispose();
  });
}
