import test from "node:test";
import assert from "node:assert/strict";

import {
  defaultNameForRelease,
  goldenGateIpswMissing,
  isGoldenGateRelease,
} from "../src/utils/goldenGate.ts";

test("isGoldenGateRelease recognizes Golden Gate identifiers and labels", () => {
  for (const value of ["golden-gate", "golden gate", "Golden Gate", "27", "26B131", "macOS 27 Golden Gate"]) {
    assert.equal(isGoldenGateRelease(value), true, String(value));
  }
  for (const value of ["tahoe", "sequoia", "26", "golden", "", null, undefined]) {
    assert.equal(isGoldenGateRelease(value), false, String(value));
  }
});

test("defaultNameForRelease only rewrites the default Tahoe name", () => {
  assert.equal(defaultNameForRelease("golden-gate", "macOS-Tahoe"), "Golden-Gate");
  assert.equal(defaultNameForRelease("golden-gate", ""), "Golden-Gate");
  assert.equal(defaultNameForRelease("golden-gate", "My-VM"), "My-VM");
  assert.equal(defaultNameForRelease("tahoe", "macOS-Tahoe"), "macOS-Tahoe");
});

test("goldenGateIpswMissing requires an IPSW only for Golden Gate", () => {
  assert.equal(goldenGateIpswMissing("golden-gate", ""), true);
  assert.equal(goldenGateIpswMissing("golden-gate", "   "), true);
  assert.equal(goldenGateIpswMissing("golden-gate", "/tmp/UniversalMac.ipsw"), false);
  assert.equal(goldenGateIpswMissing("tahoe", ""), false);
});
