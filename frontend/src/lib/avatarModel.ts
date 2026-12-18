/** Where the 3D avatar model lives (public/avatar/jarvis.glb). */
export const MODEL_URL = "/avatar/jarvis.glb";

/** true only if a real model file is served (a dev server answers missing files with the HTML page). */
export async function modelExists(): Promise<boolean> {
  try {
    const r = await fetch(MODEL_URL, { method: "HEAD" });
    const type = r.headers.get("content-type") ?? "";
    return r.ok && !type.includes("text/html");
  } catch {
    return false;
  }
}
