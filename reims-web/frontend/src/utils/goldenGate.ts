/** Helpers for the macOS 27 Golden Gate installation flow in the web wizard. */

export function isGoldenGateRelease(release?: string | null): boolean {
  const value = String(release ?? "")
    .trim()
    .toLowerCase()
    .replace(/[\s_]+/g, "-");
  return (
    value === "golden-gate" ||
    value === "goldengate" ||
    value === "27" ||
    value === "26b131" ||
    value.includes("golden-gate") ||
    value.includes("golden gate")
  );
}

/** Default VM name when switching the release selector to Golden Gate. */
export function defaultNameForRelease(release: string, currentName: string): string {
  const trimmed = currentName.trim();
  if (isGoldenGateRelease(release) && (!trimmed || trimmed === "macOS-Tahoe")) {
    return "Golden-Gate";
  }
  return currentName;
}

/** Golden Gate needs the user-supplied Apple IPSW before creating the VM. */
export function goldenGateIpswMissing(release: string, ipsw?: string | null): boolean {
  return isGoldenGateRelease(release) && !String(ipsw ?? "").trim();
}
