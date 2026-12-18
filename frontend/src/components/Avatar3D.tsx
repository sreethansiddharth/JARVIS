import { useEffect, useRef } from "react";
import type { AvatarState } from "./Avatar";

/** v1.20: the 3D male avatar. Loads public/avatar/jarvis.glb (any rigged humanoid) with three.js, which is only
 *  fetched when the model exists. It plays the model's own idle clip if it has one, breathes, and while JARVIS speaks
 *  it nods the head and drives a mouth/jaw blendshape when the model has one. Calls onFail so the drawing can take over. */
import { MODEL_URL } from "../lib/avatarModel";

export default function Avatar3D({ state, onFail, className = "" }: { state: AvatarState; onFail: () => void; className?: string }) {
  const host = useRef<HTMLDivElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let disposed = false;
    let cleanup = () => {};

    (async () => {
      try {
        const THREE = await import("three");
        const { GLTFLoader } = await import("three/examples/jsm/loaders/GLTFLoader.js");
        if (disposed) return;
        const gltf = await new GLTFLoader().loadAsync(MODEL_URL);
        if (disposed) return;

        const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
        renderer.outputColorSpace = THREE.SRGBColorSpace;
        el.appendChild(renderer.domElement);
        renderer.domElement.style.cssText = "width:100%;height:100%;display:block";

        const scene = new THREE.Scene();
        const camera = new THREE.PerspectiveCamera(26, 1, 0.1, 100);
        scene.add(new THREE.HemisphereLight(0xffffff, 0x220508, 1.1));
        const key = new THREE.DirectionalLight(0xffffff, 1.6);
        key.position.set(1.5, 2.5, 3);
        scene.add(key);
        const rim = new THREE.DirectionalLight(0xff3b4f, 2.4); // the red HUD rim light
        rim.position.set(-3, 2, -2);
        scene.add(rim);

        const model = gltf.scene;
        scene.add(model);
        // frame the whole body, centred, feet near the bottom
        const box = new THREE.Box3().setFromObject(model);
        const size = box.getSize(new THREE.Vector3());
        const center = box.getCenter(new THREE.Vector3());
        model.position.sub(center);
        const dist = (size.y / 2 / Math.tan((camera.fov * Math.PI) / 360)) * 1.15;
        camera.position.set(0, 0, dist);

        let mixer: InstanceType<typeof THREE.AnimationMixer> | null = null;
        const idle = gltf.animations.find((a) => /idle|stand|breath/i.test(a.name)) ?? gltf.animations[0];
        if (idle) {
          mixer = new THREE.AnimationMixer(model);
          mixer.clipAction(idle).play();
        }
        let head: InstanceType<typeof THREE.Object3D> | null = null;
        const morphs: { influences: number[]; index: number }[] = [];
        model.traverse((o) => {
          if (!head && /head/i.test(o.name) && !/headtop|end/i.test(o.name)) head = o;
          const m = o as InstanceType<typeof THREE.Mesh>;
          const dict = m.morphTargetDictionary;
          if (dict && m.morphTargetInfluences) {
            for (const k of Object.keys(dict)) if (/mouthopen|jawopen|viseme_aa|^aa$/i.test(k)) morphs.push({ influences: m.morphTargetInfluences, index: dict[k] });
          }
        });

        const resize = () => {
          const w = el.clientWidth || 1;
          const h = el.clientHeight || 1;
          renderer.setSize(w, h, false);
          camera.aspect = w / h;
          camera.updateProjectionMatrix();
        };
        resize();
        const ro = new ResizeObserver(resize);
        ro.observe(el);

        const clock = new THREE.Clock();
        const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        const baseY = model.position.y;
        let raf = 0;
        const loop = () => {
          raf = requestAnimationFrame(loop);
          const dt = clock.getDelta();
          const t = clock.elapsedTime;
          const speaking = stateRef.current === "speaking";
          mixer?.update(dt);
          if (!reduced) {
            model.position.y = baseY + Math.sin(t * 1.6) * 0.004 * size.y; // breathing
            model.rotation.y = Math.sin(t * 0.4) * 0.12; // slow look-around
            const h = head as InstanceType<typeof THREE.Object3D> | null;
            if (speaking && h && !idle) h.rotation.x = Math.sin(t * 5) * 0.03;
          }
          const open = speaking ? Math.abs(Math.sin(t * 11)) * 0.7 : 0;
          morphs.forEach((m) => (m.influences[m.index] = open));
          renderer.render(scene, camera);
        };
        loop();

        cleanup = () => {
          cancelAnimationFrame(raf);
          ro.disconnect();
          renderer.dispose();
          renderer.domElement.remove();
        };
        if (disposed) cleanup();
      } catch {
        if (!disposed) onFail();
      }
    })();

    return () => {
      disposed = true;
      cleanup();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <div ref={host} role="img" aria-label={`JARVIS avatar, ${state}`} className={className} />;
}
