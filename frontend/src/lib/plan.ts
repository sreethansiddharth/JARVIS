// Pure helpers for editing a project plan in the UI. The server re-validates everything on save.
import type { Plan, PlanVersion } from "./api";

export function removeVersion(plan: Plan, folder: string): Plan {
  return {
    ...plan,
    versions: plan.versions
      .filter((v) => v.folder !== folder)
      .map((v) => ({ ...v, depends_on: v.depends_on.filter((d) => d !== folder) })),
  };
}

export function moveVersion(plan: Plan, folder: string, delta: -1 | 1): Plan {
  const i = plan.versions.findIndex((v) => v.folder === folder);
  const j = i + delta;
  if (i < 0 || j < 0 || j >= plan.versions.length) return plan;
  const versions = [...plan.versions];
  [versions[i], versions[j]] = [versions[j], versions[i]];
  return { ...plan, versions };
}

/** Rename a version's display name. The folder (its identity) stays the same unless `folder` is given. */
export function updateVersion(plan: Plan, folder: string, patch: Partial<PlanVersion>): Plan {
  const newFolder = patch.folder ?? folder;
  return {
    ...plan,
    versions: plan.versions.map((v) => {
      const dep = v.depends_on.map((d) => (d === folder ? newFolder : d));
      return v.folder === folder ? { ...v, ...patch, id: newFolder, depends_on: dep } : { ...v, depends_on: dep };
    }),
  };
}

export const lines = (text: string): string[] =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

export const STATUS_LABEL: Record<string, string> = {
  planning: "Planning...",
  plan_review: "Plan ready for review",
  building: "Building",
  integrating: "Integrating",
  done: "Done",
  failed: "Stopped (needs attention)",
  cancelled: "Cancelled",
};
