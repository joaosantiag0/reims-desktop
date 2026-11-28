import test from "node:test";
import assert from "node:assert/strict";
import { computeNormalizedImageCoords } from "./consoleCoords.ts";

test("pillarbox (wide container, e.g. maximized/fullscreen 16:9 image in wider box)", () => {
  // 1920x1080 image rendered inside a 1600x600 container with object-contain:
  // rendered height = 600, rendered width = 600 * (16/9) = 1066.6667, offsetX = (1600 - 1066.6667)/2 = 266.6667
  const rect = { left: 100, top: 50, width: 1600, height: 600 };
  const leftEdge = computeNormalizedImageCoords(100 + 266.6667, 50 + 300, rect, 1920, 1080);
  assert.ok(Math.abs(leftEdge.x - 0) < 1e-4);
  assert.ok(Math.abs(leftEdge.y - 0.5) < 1e-4);

  const rightEdge = computeNormalizedImageCoords(100 + 1600 - 266.6667, 50 + 600, rect, 1920, 1080);
  assert.ok(Math.abs(rightEdge.x - 1) < 1e-4);
  assert.ok(Math.abs(rightEdge.y - 1) < 1e-4);

  // Center stays (0.5, 0.5)
  const center = computeNormalizedImageCoords(100 + 800, 50 + 300, rect, 1920, 1080);
  assert.ok(Math.abs(center.x - 0.5) < 1e-4);
  assert.ok(Math.abs(center.y - 0.5) < 1e-4);
});

test("letterbox (tall container)", () => {
  // 1920x1080 image rendered inside a 960x1000 container:
  // rendered width = 960, rendered height = 540, offsetY = (1000 - 540)/2 = 230
  const rect = { left: 0, top: 0, width: 960, height: 1000 };
  const topLeft = computeNormalizedImageCoords(0, 230, rect, 1920, 1080);
  assert.ok(Math.abs(topLeft.x - 0) < 1e-6);
  assert.ok(Math.abs(topLeft.y - 0) < 1e-6);

  const bottomRight = computeNormalizedImageCoords(960, 230 + 540, rect, 1920, 1080);
  assert.ok(Math.abs(bottomRight.x - 1) < 1e-6);
  assert.ok(Math.abs(bottomRight.y - 1) < 1e-6);
});

test("clamps clicks inside black bars to [0, 1]", () => {
  const rect = { left: 0, top: 0, width: 1600, height: 600 };
  const inLeftBar = computeNormalizedImageCoords(50, 300, rect, 1920, 1080);
  assert.equal(inLeftBar.x, 0);
  assert.ok(Math.abs(inLeftBar.y - 0.5) < 1e-4);
});
