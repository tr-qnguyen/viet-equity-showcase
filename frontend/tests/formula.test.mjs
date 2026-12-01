import { test } from "node:test";
import assert from "node:assert/strict";
import { apply } from "../src/formula.ts";

test("four operations", () => {
  assert.equal(apply(10, "+", 4), 14);
  assert.equal(apply(10, "-", 4), 6);
  assert.equal(apply(10, "*", 4), 40);
  assert.equal(apply(10, "/", 4), 2.5);
});
test("missing input, division by zero and non-finite give null", () => {
  assert.equal(apply(null, "+", 1), null);
  assert.equal(apply(1, "*", undefined), null);
  assert.equal(apply(5, "/", 0), null);
  assert.equal(apply(Infinity, "+", 1), null);
  assert.equal(apply(1e308, "*", 1e308), null);
});
test("negative values are kept (losses)", () => {
  assert.equal(apply(-50, "/", 200), -0.25);
});
